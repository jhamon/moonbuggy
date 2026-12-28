"""Run each mutant in a forked child instead of a fresh interpreter.

Why this exists: the first comparative benchmark had moonbuggy 12x SLOWER than
mutmut on a workload where coverage-guided selection should have won easily
(0.82s for 108 mutants against our 10.13s for 84). Selection was working
perfectly -- it was the per-mutant `python -m pytest` subprocess that cost
everything. Interpreter startup plus importing pytest plus collection ran to
roughly 120ms per mutant, and the selected tests themselves took a fraction of
that. We were measuring process creation, not mutation testing.

Forking solves it because the expensive work is done once. The parent imports
pytest and does nothing else; each child inherits that memory, applies its
mutation, and runs only its own tests. A fork is a few milliseconds.

The parent must NEVER import the module under test. If it did, every child
would inherit an already-imported unmutated module, install() would evict it
from sys.modules but the parent's copy would still be there for the next fork,
and mutations would silently do nothing -- a false SURVIVED, the same failure
mode as the xdist bug from a third direction.

POSIX only. Windows has no fork, so runner.py keeps the subprocess path as a
fallback rather than this being the only way to run.
"""

import contextlib
import json
import os
import pickle
import signal
import sys
import time
from collections.abc import Callable, Iterable
from typing import Literal, NamedTuple, TypedDict, cast

from .killreason import TESTS_ERRORED, KillReason
from .mutant import Mutant

FORK_AVAILABLE = hasattr(os, "fork")

PYTEST_OK = 0
PYTEST_TESTS_FAILED = 1

# Exit code the child uses when pytest itself raised before returning a code.
CHILD_CRASHED = 70

# The statuses a mutant run can settle to. Every one of these is decided in a
# child and reported back to a parent -- the whole reason this module exists
# is that the decision is made in a process this one did not create by import,
# so it has to travel back as data rather than being read off a return value
# in the same frame.
#
# UNAPPLIED is meant to stay internal: it means the warm host's grandchild
# could not swap the mutation into an already-imported module, and the
# caller is supposed to retry that job coldly rather than report it.
# `run_warm_session`'s caller does exactly that (runner._rerun_unapplied
# scrubs every UNAPPLIED before building a Result). `run_warm_batch`'s
# caller (runner._run_forked_batch) does not -- it builds a Result straight
# from the returned statuses with no filtering -- so UNAPPLIED can reach a
# Result on that path today. Pre-existing gap, not introduced or fixed here.
#
# KILLED_BY_ERROR is a kill like KILLED -- the mutation was noticed -- but the
# tests errored out rather than objecting. `moonbuggy.killreason` explains why
# the two are different findings about the suite.
Status = Literal[
    "SURVIVED",
    "KILLED",
    "KILLED_BY_ERROR",
    "TIMEOUT",
    "SUSPICIOUS",
    "UNAPPLIED",
]


class Job(NamedTuple):
    """One mutant queued to run, paired with the tests selected for it.

    Direction: parent -> child. Every fork-per-mutant path (`run_batch`,
    `run_warm_batch`'s warm host, `_fork_grandchildren`) receives a list of
    these as a plain in-process argument -- the child inherits it via `fork`,
    so nothing is actually serialised. `run_warm_session` is the one path
    where a `Job` list really does cross a pipe: `build_jobs` returns it in
    the parent, and it is pickled to the warm host.

    Named because every call site destructures it as `mutant, selected =
    job` -- the two fields already have names in the reader's head, just not
    in the code before this.
    """

    mutant: Mutant
    selected: list[str]


class WarmSessionEvidence(TypedDict):
    """What the warm host learned from running the suite, sent back once.

    Direction: child (the warm host) -> parent. Pickled across the status
    pipe by `_warm_session_host` right after its coverage (and probe) runs
    finish, and unpickled in `run_warm_session` before `build_jobs` is called
    with it as the parent's only evidence about what happened in the child.
    """

    runs: list[dict[str, str]]
    """One ``{node_id: outcome}`` mapping per unmutated run: the coverage-pass
    run first, then one per flakiness probe. Same shape ``baseline.classify``
    consumes."""
    startup: float
    coverage_seconds: float
    probe_seconds: float


class WarmSessionOutcome(NamedTuple):
    """What `run_warm_session` hands back once every job has settled.

    Not itself pickled -- assembled in the parent from data that already
    crossed the pipe (the evidence above, and one streamed frame per job) --
    but named for the same reason as `Job`: `run_session` destructures it
    positionally as `jobs, statuses, child_seconds, child_wall_seconds, tails
    = outcome`, and those five names belong on the type, not just at the call
    site.
    """

    jobs: list[Job]
    statuses: list[Status]
    child_seconds: float
    child_wall_seconds: float
    tails: dict[int, str | None]
    """Job index -> captured child output, on the statuses that carry
    evidence. Kept here as well as handed to `on_result`, so the final
    in-order results carry the same evidence the streamed ones did."""


def available() -> bool:
    """Whether this platform can fork. False on Windows, where the subprocess
    path in runner.py is used instead."""
    return FORK_AVAILABLE


def warm_up() -> None:
    """Import pytest in the parent so children inherit it already loaded.

    Deliberately imports nothing from the project under test -- see the module
    docstring for why that would be a correctness bug rather than a slow path.
    """
    import pytest

    # Referenced so the import is not "unused" -- its value is not needed,
    # only the side effect of pytest being loaded into sys.modules.
    _ = pytest


def _faulthandler_timeout(timeout: float) -> list[str]:
    """pytest args that make a hung child dump its stack before the parent kills it.

    pytest's built-in faulthandler plugin dumps every thread's traceback to the
    real fd 2 -- OUTSIDE pytest's own capture -- when a test runs longer than
    the given seconds. Off by default in pytest; on here, at one second less
    than the parent's kill timeout, so a mutant that hangs has its hang
    location in the captured tail instead of nothing at all. The dump changes
    no exit code and no outcome: the child still hangs, the parent still kills
    it, the status is still TIMEOUT.

    Spelled as an `-o` ini override rather than a CLI flag on purpose: the ini
    key exists in every pytest this tool runs against, while the plugin's CLI
    flag spelling has moved between versions -- and an unrecognised argument
    would turn every mutant run in a project into a usage-error SUSPICIOUS,
    which is a verdict change, not a capture failure.

    Args:
        timeout: the parent's per-mutant kill timeout, in seconds.

    Returns:
        the args to append to a mutant run's pytest arguments. Empty when the
            timeout is too small to leave the dump a chance to land.
    """
    seconds = int(timeout) - 1
    if seconds < 1:
        return []
    return ["-o", f"faulthandler_timeout={seconds}"]


def run_in_fork(
    project_dir: str | os.PathLike[str],
    mutant: Mutant,
    selected: Iterable[str],
    timeout: float,
    install_mutation: Callable[[Mutant], None],
    child_output_tail: list[str | None] | None = None,
) -> Status:
    """Fork, apply the mutation in the child, run its tests. Returns a status.

    Args:
        project_dir: project root; the child chdirs here.
        mutant: the mutation to apply in the child.
        selected: the tests to run for this mutant.
        timeout: seconds before the child is called TIMEOUT.
        install_mutation: called in the child to apply the mutation.
        child_output_tail: a one-slot out-list, filled with the captured child
            stderr on the statuses that carry evidence. None skips capture
            bookkeeping; the drain still runs, since only the parent can keep
            the pipe from ever blocking the child.

    Returns:
        the child's status, decided by its exit code.
    """
    read_fd, write_fd = os.pipe()
    taps = _ChildTaps()
    out_write, err_write = taps.open()
    pid = os.fork()

    if pid == 0:
        os.close(read_fd)
        _child(
            project_dir,
            mutant,
            selected,
            install_mutation,
            write_fd,
            taps,
            _faulthandler_timeout(timeout),
        )
        # _child never returns; os._exit is called inside it.

    os.close(write_fd)
    os.close(out_write)
    os.close(err_write)
    return _parent(pid, read_fd, taps, timeout, child_output_tail)


def _rewire_child_streams() -> None:
    """Bind sys.stdout/sys.stderr to fresh writers over the child's fds 1 and 2.

    Called in a forked child right after `adopt_in_child`. Fresh wrappers,
    never `sys.__stdout__`: even when that name is fd-backed it is the same
    object the parent wrote through, and its buffer still holds the parent's
    unwritten output -- flushing it here would land parent text in the child's
    capture. Best-effort throughout: a rewire that fails leaves the inherited
    objects in place, which costs evidence, never a status.
    """
    try:
        # Built-in open over the raw fds. SIM115 is deliberate: these streams
        # are never closed in-process -- they are the child's evidence channel
        # for the rest of its life, and the child leaves via os._exit, which
        # closes every fd regardless.
        sys.stdout = open(  # noqa: SIM115  # evidence channel; closed by os._exit
            1, "w", encoding="utf-8", errors="replace", closefd=False
        )
        sys.stderr = open(  # noqa: SIM115  # evidence channel; closed by os._exit
            2, "w", encoding="utf-8", errors="replace", closefd=False
        )
    except BaseException:
        pass


def _retarget_faulthandler(session: object) -> None:
    """Point pytest's faulthandler timeout dump at this child's own stderr.

    pytest 9 arms the per-test dump timer inside `pytest_runtest_protocol`,
    from the ini value on `item.config`, and writes the dump to the fd that
    config's `pytest_configure` dup'd at startup. In a precollected
    grandchild that configure ran in the WARM HOST, so the stored fd is a
    dup of the host's stderr -- devnull -- and a hung test's dump lands
    exactly where pre-#126 output went: nowhere. Re-dup this child's own fd
    2 -- the capture tap, by the time this runs -- into the stash, so the
    same timer dumps into the captured output instead. No exit code changes:
    the child still hangs, the parent still kills it, the status is still
    TIMEOUT, now with the hang's own location in the tail.

    Best-effort: a retarget that fails leaves the dump going to the host's
    fd, which costs the evidence and nothing else.

    Args:
        session: the pre-collected `Session`, whose config holds the stash.
    """
    try:
        from _pytest.faulthandler import fault_handler_stderr_fd_key

        stash = getattr(getattr(session, "config", None), "stash", None)
        if stash is not None and fault_handler_stderr_fd_key in stash:
            stash[fault_handler_stderr_fd_key] = os.dup(2)
    except BaseException:
        pass


def _release_inherited_capture(config: object, session: object) -> bool:
    """Stop the capture a warm host started on the pytest state this child runs.

    Why this exists: the warm host builds the mutant `Config` (and pre-collects
    the `Session`) with `_prepareconfig`, and `_prepareconfig` starts pytest's
    global capture. That capture grabbed fd 1 and fd 2 in the HOST -- long
    before this fork existed -- so in a grandchild, every suspend/resume/pop
    cycle the run makes moves those fds back to the host's pre-capture state
    (devnull, or another host-owned temp file), and pytest's
    `pytest_unconfigure` writes the whole captured report out to exactly
    that. The cold paths do not have the problem: their children run a plain
    `pytest.main`, whose capture starts and ends inside the child, so its
    final pop lands on the capture taps.

    The fix is to replace the inherited capture with pytest's own null
    capture (the `--capture=no` implementation): suspend and stop the
    inherited managers so their temp files are drained and closed, then hand
    the manager a `MultiCapture` with no streams to capture. From there,
    pytest's per-test capture hooks degrade to no-ops (`--capture=no` is a
    supported mode, and this IS that mode, minus the option), fd 1 and 2 are
    never touched by pytest again, and everything the child writes -- the
    failure report included, through the fd-backed writer pytest configured
    -- lands in the capture taps.

    Best-effort on every step: a release that fails leaves the host's capture
    in place, the child loses its captured output exactly as it did before
    this existed, and the verdict is decided by the same exit code it always
    was.

    Args:
        config: the prebuilt mutant `Config` this grandchild runs under.
        session: the pre-collected `Session`, whose own `Config` was built in
            the host as well. Its capture manager is the innermost of the two
            -- it captured fds the mutant config's manager had already
            redirected -- so it is released FIRST; releasing the outer one
            first would suspend a dup of a temp file the inner release just
            closed.

    Returns:
        whether anything was released. The caller re-asserts the capture taps
            only then, because a release restores fds to the host's
            pre-capture state, which is behind the taps.
    """
    session_config = getattr(session, "config", None) if session is not None else None
    released = False
    for cfg in (session_config, config):
        if cfg is None:
            continue
        try:
            from _pytest.capture import _get_multicapture

            pluginmanager = getattr(cfg, "pluginmanager", None)
            if pluginmanager is None:
                continue
            capman = pluginmanager.getplugin("capturemanager")
            if capman is None:
                continue
            inherited = getattr(capman, "_global_capturing", None)
            if inherited is None:
                continue
            # Swap BEFORE releasing: a failure at any later step leaves the
            # manager with a working capture rather than a half-released one,
            # because the assignment happens only when everything succeeded.
            null = _get_multicapture("no")
            null.start_capturing()
            inherited.suspend_capturing()
            inherited.stop_capturing()
            capman._global_capturing = null
            released = True
        except BaseException:
            pass
    return released


def _child(
    project_dir: str | os.PathLike[str],
    mutant: Mutant,
    selected: Iterable[str],
    install_mutation: Callable[[Mutant], None],
    write_fd: int,
    taps: "_ChildTaps",
    extra_args: Iterable[str] = (),
) -> None:
    code = CHILD_CRASHED
    micros = 0
    try:
        # Capture first: even the chdir below may fail and traceback, and that
        # traceback is exactly the evidence #126 asks to keep. The taps wire
        # fd 1 and fd 2 to the parent's pipes.
        taps.adopt_in_child()
        # And point the child's own stream objects at fresh wrappers over the
        # freshly-wired fds. The fork inherited the parent's `sys.stdout`/
        # `sys.stderr` objects, which are not necessarily fd-backed -- under
        # an outer pytest they are capture buffers in the parent's image,
        # which nothing downstream can read. Even when they ARE fd-backed
        # (sys.stdout is sys.__stdout__ in a plain parent), the inherited
        # object still holds the parent's buffered-but-unwritten output in
        # its buffer, and any later flush would emit that PARENT output into
        # this child's capture pipes. Fresh wrappers over fds 1 and 2 start
        # empty; the inherited objects are dropped, NOT flushed.
        _rewire_child_streams()
        os.chdir(project_dir)

        install_mutation(mutant)

        import pytest

        from .killreason import KillReason

        # -p no:cov: the mutant run needs no coverage instrumentation, and
        # pytest-cov registers hooks on every session. -x: one failure is
        # already a kill, so there is nothing to learn from the rest.
        began = time.perf_counter()
        code = pytest.main(_mutant_args(selected, extra_args), plugins=[KillReason()])
        micros = int((time.perf_counter() - began) * 1_000_000)
        code = int(code)
    except BaseException:
        code = CHILD_CRASHED
        # The child's own account of its crash, onto the captured stderr. The
        # pre-#126 behaviour was silence; this prints to the pipe (never the
        # parent's terminal, guarded by `wired`) and is evidence only.
        if taps.wired:
            with contextlib.suppress(BaseException):
                import traceback

                traceback.print_exc()
    finally:
        # Flush the child's own streams into the capture pipes before the
        # exit that skips atexit: pytest's report sits in sys.stdout's buffer
        # here, and os._exit would drop it. Best-effort -- a flush that fails
        # costs evidence, never a status.
        with contextlib.suppress(BaseException):
            sys.stdout.flush()
            sys.stderr.flush()
        with contextlib.suppress(OSError):
            os.write(write_fd, _child_payload(code, micros))
        # os._exit, not sys.exit: skips atexit handlers and buffer flushing that
        # belong to the parent's state, which this child only borrowed.
        os._exit(0)


def prebuild_mutant_config(extra_args: Iterable[str] = ()) -> object | None:
    """Build the pytest `Config` every mutant run needs, once, in the warm host.

    `pytest.main` is two things: `_prepareconfig`, which parses the arguments,
    registers plugins, walks the entry points and loads the initial conftests;
    and then the session that actually collects and runs. Profiling one warm
    grandchild put the first at **4.4ms of an 11ms run** -- and its answer is
    identical for every mutant, because the only thing that differs between
    mutants is which node ids to run.

    So it is built here, before the first fork, and each grandchild inherits a
    copy and points it at its own node ids. The move is the same as the other
    prebuilds: hoist a per-mutant constant into the host.

    **Why nothing is shared between mutants.** Sharing a `Config` between
    mutants *in one process*
    would be the deferred hypothesis, and its failure mode -- state from one
    mutant surviving into the next -- is the thing the whole design exists to
    prevent. Nothing is shared between mutants here. Each grandchild is a
    separate process that gets its own copy-on-write copy of a config built
    before any mutation existed, uses it exactly once, and exits. Two mutants
    can no more see each other's config than they can see each other's
    `sys.modules`.

    Built with no node ids: the ids are per-mutant, and everything expensive
    about the config is not.

    Args:
        extra_args: pytest arguments every mutant run shares.

    Returns:
        the `Config`, or None if it could not be built -- in which case each
        grandchild falls back to a plain `pytest.main`, which is slower and
        identical in every other respect.
    """
    try:
        from _pytest.config import _prepareconfig

        return _prepareconfig(
            _mutant_args((), extra_args, False), [_SELECTED_ONLY, _KILL_REASON]
        )
    except BaseException:
        # Private pytest API. If a future version moves it, the fallback is a
        # slower run rather than a wrong one, so this must not be fatal.
        return None


def _missing_node_ids(error: BaseException) -> list[str]:
    """Recover the node ids pytest could not resolve from its UsageError.

    pytest collects every argument it was given and only then raises, listing
    each unresolved id in the exception's ``args`` -- either as
    ``not found: <id>`` (nothing matched under any collector) or as
    ``found no collectors for <id>`` (no plugin offered to collect it). Both
    spellings name exactly one id on their first line; anything else in
    ``args`` is an unrelated usage complaint and is ignored.

    The ids come back as pytest spells them at collection time -- absolute
    when it resolved the argument against the invocation directory -- so
    :func:`_drop_missing` matches them back onto the caller's ids rather
    than this function pre-normalising.
    """
    missing: list[str] = []
    for message in getattr(error, "args", ()):
        text = str(message)
        for marker in ("not found: ", "found no collectors for "):
            if text.startswith(marker):
                missing.append(text[len(marker) :].split("\n", 1)[0])
                break
    return missing


def _names_missing(node_id: str, missing: list[str]) -> bool:
    """True when ``node_id`` is one of the ``missing`` ids pytest named.

    pytest may spell the id absolute -- resolved against the invocation
    directory -- where the caller passed it relative. A suffix match on a
    path boundary is the join: ``/proj/tests/x.py::t`` names the same test
    as ``tests/x.py::t``, and the boundary check keeps ``b.py::t`` from
    matching ``ab.py::t``.
    """
    for gone in missing:
        if gone == node_id:
            return True
        if gone.endswith(node_id) and gone[-len(node_id) - 1] in "/\\":
            return True
    return False


def warn_dropped_ids(missing: list[str]) -> None:
    """Say, naming them, which selected node ids are being given up on.

    Public because both run paths -- the warm host's precollect and the
    serial path's selection filter -- drop unresolvable ids and owe the user
    the same warning about it.

    Printed to stderr rather than ``warnings.warn`` on purpose: the warm
    host runs under the project's own pytest config, and a project with
    ``filterwarnings = ["error"]`` would escalate the warning into the very
    collection crash this function exists to explain away. The CLI's other
    warnings (``cli/exec.py``) use the same ``moonbuggy: warning:`` shape.
    """
    print(
        f"moonbuggy: warning: dropping {len(missing)} test node id(s) pytest "
        "cannot resolve; mutants whose selection only names these get no "
        "verdict: " + ", ".join(missing),
        file=sys.stderr,
    )


def precollect(
    config: object,
    node_ids: Iterable[str],
    extra_args: Iterable[str] = (),
) -> object | None:
    """Collect every test any mutant can select, once, in the warm host.

    With the prebuilds landed, `cProfile` put `perform_collect` at **4ms of a
    6.3ms warm grandchild** -- the largest thing left in the process that
    repeats. And its input is the same for every mutant: the union of the node
    ids selection can ask for is known before the first fork, and collecting
    that union once is collecting a superset of every mutant's own selection.

    So the host builds the `Session`, runs `pytest_sessionstart` and collects.
    Each grandchild inherits it, keeps the items its own node ids name, and
    runs those -- 6.3ms to 2.3ms in the micro-benchmark, for 5-12ms paid once.

    **Why nothing is shared between mutants.** The collection happens before
    any mutation exists. Each grandchild gets its own copy-on-write copy of
    it, filters it, runs it once and exits; no two mutants share a process, so
    neither can see the other's items any more than it can see the other's
    `sys.modules`. What makes that safe *here specifically* is that codeswap
    replaces a function's `__code__` in place rather than rebinding the name,
    so an item collected before the swap still reaches the mutated code --
    the same property that already makes the host's own imports safe to
    inherit.

    **Why this gets its own config.** Collecting configures the config it
    runs under, registers plugins (the session, the fixture manager, the
    terminal reporter) and mutates `args`. All of that is exactly what the
    prebuilt mutant config must NOT have picked up when the grandchild later
    runs it: a half-configured config makes the fallback grandchild fail in
    one of several ways -- a registered Session under the name "session"
    makes `wrap_session` raise "Plugin name already registered", a
    `_do_configure`d config trips `assert not self._configured` -- and each
    failure is a CHILD_CRASHED per mutant, read as SUSPICIOUS
    execution_crash for the whole run. Found on humanize 4.16.0, where one
    unresolvable duplicate-named test id under pytest 9 rejected the whole
    precollect. So this builds a throwaway config for the collection and
    leaves the caller's untouched: on failure the caller falls back to the
    pristine one, and on success the session's config IS this throwaway and
    nothing else ever runs under it.

    Args:
        config: the config from :func:`prebuild_mutant_config`, kept pristine
            for the fallback grandchild.
        node_ids: every test node id any mutant selects.
        extra_args: the pytest arguments every mutant run shares. The
            collected session runs under them, exactly as the grandchild
            would have: a project whose args change what fails (`-W error`
            being the sharpest case) must not be collected under arguments
            that cannot fail.

    Returns:
        the collected `Session`, or None to fall back to collecting inside
            each grandchild. None on any failure, including a collection error:
            a session that could not collect cleanly must not be the one every
            mutant is judged against.

        Node ids pytest cannot resolve are the one collection failure that
        says nothing about the suite: they are dropped -- with a warning
        naming them -- and collection is retried once with what remains, so
        one stale or unrepr-able id costs the mutants that select it their
        verdict, not the whole run its collected session. Only when nothing
        resolves, or the usage error names no id at all, does precollect
        return None.
    """
    ids = sorted(set(node_ids))
    if not ids:
        return None
    try:
        from _pytest.config import UsageError, _prepareconfig
    except BaseException:
        return None

    session: object | None = None
    # One retry, not a loop: the first pass drops the ids the error names,
    # so a second failure names nothing new and a third attempt could only
    # spin.
    for _attempt in range(2):
        try:
            collect_config = _prepareconfig(
                _mutant_args((), extra_args, False), [_SELECTED_ONLY, _KILL_REASON]
            )
        except BaseException:
            return None
        session = None
        try:
            from _pytest.main import Session

            collect_config.args = ids
            collect_config.option.file_or_dir = ids
            session = Session.from_config(collect_config)
            session.exitstatus = 0
            # Both of these ran once per grandchild before and now run once here.
            # The mirror-image `pytest_sessionfinish` stays in the grandchild, so
            # a plugin still sees exactly one finish per process that runs tests.
            collect_config._do_configure()
            collect_config.hook.pytest_sessionstart(session=session)
            session.perform_collect()
        except UsageError as error:
            # An id pytest cannot resolve is a property of the coverage map,
            # not of the suite -- the other ids may all be fine. Give up on
            # exactly the ones the error names and retry with the rest.
            missing = _missing_node_ids(error)
            if not missing:
                return None
            remaining = [
                node_id for node_id in ids if not _names_missing(node_id, missing)
            ]
            if len(remaining) == len(ids):
                # Nothing the error names maps back onto an id we passed;
                # dropping nothing would spin the retry.
                return None
            warn_dropped_ids([node_id for node_id in ids if node_id not in remaining])
            if not remaining:
                return None
            ids = remaining
            continue
        except BaseException:
            return None
        break
    else:
        # Both attempts hit unresolvable ids. Unreachable in practice -- the
        # retry's ids all resolved or the loop returned -- but the fallback
        # is the pre-fix behaviour, never a half-collected session.
        return None
    if session.testsfailed or session.shouldstop or not session.items:
        # A collection error here would otherwise be inherited by every
        # grandchild at once, turning one broken import into a whole run of
        # confident wrong statuses.
        return None
    return session


def _run_precollected(config: object, session: object, selected: Iterable[str]) -> int:
    """Run the pre-collected items this mutant's node ids name, and no others.

    Replaces `pytest_cmdline_main` rather than calling it, because the whole
    point is to skip the collection `_main` would do. The exit codes are
    computed the way `_main` computes them, so a caller reading the code
    cannot tell which path produced it.
    """
    from _pytest.config import ExitCode

    # `session.Failed`, not `_pytest.outcomes.Failed`: `-x` stopping the loop
    # raises `_pytest.main.Failed`, and the two are unrelated classes with the
    # same name. Catching the wrong one turned every mutant its tests actually
    # killed into a crashed grandchild -- reported SUSPICIOUS, on exactly the
    # shape whose tests can fail. Taken off the session rather than imported,
    # so it cannot drift from the class the loop raises.
    failed = type(session).Failed  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute

    _KILL_REASON.reset()
    wanted = set(selected)
    session.items = [i for i in session.items if i.nodeid in wanted]  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
    session.testscollected = len(session.items)  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
    try:
        try:
            config.hook.pytest_runtestloop(session=session)  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
        except failed:
            # `-x` stopping the loop. A kill, not a crash.
            session.exitstatus = ExitCode.TESTS_FAILED  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
        else:
            if session.testsfailed:  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
                session.exitstatus = ExitCode.TESTS_FAILED  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
            elif session.testscollected == 0:  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
                session.exitstatus = ExitCode.NO_TESTS_COLLECTED  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
            else:
                session.exitstatus = ExitCode.OK  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
        config.hook.pytest_sessionfinish(  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
            session=session,
            exitstatus=session.exitstatus,  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
        )
        return int(session.exitstatus)  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
    finally:
        # Still the unraisable-exception plugin's chance to speak. See
        # `_run_prebuilt` for why that is not optional.
        config._ensure_unconfigure()  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute


class _SelectedOnly:
    """Stop collection descending into files no selected node id names.

    `Dir.collect` scans its whole directory and asks
    :func:`pytest_collect_file` about every entry, so a mutant selecting two
    tests in one file still built a `Module` node for all forty files in the
    suite. `Session.collect` then discards the thirty-nine it was not asked
    for. Profiling the warm grandchild put collection at **55% of
    what was left**, almost all of it that discarding.

    `pytest_ignore_collect` is the supported way to say so up front. The set
    it skips is exactly the set `Session.collect` was going to throw away, so
    what is collected -- and therefore what runs -- does not change.

    Deliberately conservative in both directions. A path is skipped only when
    it is positively known to hold no selected test: anything not resolvable,
    and every directory on the way to a selected file, collects as before. And
    `None` rather than `False` is returned for those, so this only ever adds
    an opinion where it has one and never overrules another plugin's.

    One instance is registered in the prebuilt config, before the fork; each
    grandchild sets it to its own ids in its own copy. Nothing crosses
    between mutants, for the same reason the config itself does not.
    """

    def __init__(self) -> None:
        self._files: frozenset[str] = frozenset()
        self._dirs: frozenset[str] = frozenset()

    def select(self, node_ids: Iterable[str]) -> None:
        """Restrict collection to the files naming these node ids."""
        from pathlib import Path

        files: set[str] = set()
        dirs: set[str] = set()
        for node_id in node_ids:
            relative = node_id.split("::")[0]
            if not relative:
                # A bare "::test_x" names no file, so there is nothing to
                # restrict to and everything must stay collectable.
                self._files = self._dirs = frozenset()
                return
            path = Path(relative)
            if not path.is_absolute():
                path = Path(os.getcwd()) / path
            # Real paths on both sides of the comparison: pytest's come from
            # scanning the directory, a node id's is built from the cwd, and
            # on a machine where the project sits under a symlink (/tmp on
            # macOS) those two spellings differ.
            resolved = os.path.realpath(path)
            files.add(resolved)
            dirs.update(str(parent) for parent in Path(resolved).parents)
        self._files = frozenset(files)
        self._dirs = frozenset(dirs)

    def pytest_ignore_collect(self, collection_path: object) -> bool | None:
        """True for a path that cannot hold a selected test, else None."""
        if not self._files:
            return None
        path = os.path.realpath(str(collection_path))
        if path in self._files or path in self._dirs:
            return None
        return True


# Registered in the prebuilt config; pointed at each grandchild's own ids by
# `_run_prebuilt`, in that grandchild's own copy of the process.
_SELECTED_ONLY = _SelectedOnly()

# Also registered in the prebuilt config, and reset by each grandchild in its
# own copy for the same reason: the host builds the config before any mutation
# exists, so whatever it left in this object belongs to no mutant.
_KILL_REASON = KillReason()


def _run_prebuilt(config: object, selected: Iterable[str]) -> int:
    """Run one mutant's tests using a config built before the fork.

    `config.args` is what `Session.perform_collect` collects from, and it is
    the only part of the config that differs between mutants. `file_or_dir` is
    the parsed option it was derived from, kept in step so anything reading
    the option rather than the attribute sees the same answer.
    """
    ids = list(selected)
    _SELECTED_ONLY.select(ids)
    _KILL_REASON.reset()
    config.args = ids  # type: ignore[attr-defined]  # a pytest Config, not typed here
    config.option.file_or_dir = ids  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
    try:
        return int(config.hook.pytest_cmdline_main(config=config))  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute
    finally:
        # Still run the unconfigure hooks, so the unraisable-exception plugin
        # gets its say. A mutant that manifests only as an unraisable
        # exception would otherwise be reported SURVIVED -- the failure mode
        # identified when the unconfigure-hook gap was first hunted down.
        config._ensure_unconfigure()  # type: ignore[attr-defined]  # pytest's typeshed omits this runtime attribute


def _mutant_args(
    selected: Iterable[str],
    extra_args: Iterable[str] = (),
    rewrite_asserts: bool = True,
) -> list[str]:
    """pytest arguments for one mutant's run, inside an already-chdir'd child.

    `--rootdir` is pinned to the cwd, which the child has already set to the
    project root. Without it, pytest can infer a rootdir above the project and
    then fail to resolve the very node ids the coverage map recorded -- which
    is not a hypothetical, it is what three of the five real-world suites did.

    `-p no:cov`: the mutant run needs no coverage instrumentation, and
    pytest-cov registers hooks on every session. `-x`: one failure is already a
    kill, so there is nothing to learn from the rest.

    `extra_args` carries whatever the project's own test command needs. It is
    not optional decoration: a project run with `--doctest-modules` has doctest
    node ids in its coverage map, and pytest cannot select one without the flag
    that creates it. Omitting it here made every such mutant exit with a usage
    error and be reported SUSPICIOUS -- 315 of 434 on boltons.

    `rewrite_asserts=False` adds `--assert=plain`, and only the warm
    grandchild passes it. Deciding which installed plugins to mark for
    assertion rewriting means walking the file list of every installed
    distribution, which profiling put at 26% of a warm `pytest.main` -- work
    whose answer is the same for every mutant in the run.

    Skipping it costs the warm grandchild nothing, for two independent
    reasons: the host imported and rewrote every test module during the
    coverage pass, so the mutant run imports none of them again; and the
    host's rewrite hook is still in the grandchild's `sys.meta_path`, so
    anything that *did* import late would be rewritten by it anyway. What the
    flag turns off is this session installing a second hook and recomputing
    the same answer.

    It goes ahead of `extra_args` so a project that sets its own
    `--assert` still wins.
    """
    import os as _os

    return [
        "-q",
        "-p",
        "no:cacheprovider",
        "--rootdir",
        _os.getcwd(),
        "-p",
        "no:cov",
        "-x",
        *([] if rewrite_asserts else ["--assert=plain"]),
        *extra_args,
        *selected,
    ]


def run_pytest_in_fork(
    cwd: str | os.PathLike[str],
    args: list[str],
    env_updates: dict[str, str],
    timeout: float,
) -> int | None:
    """Run pytest.main in a forked child. Returns its exit code, or None on timeout.

    Used for the coverage pass. That pass was a `python -m pytest` subprocess and
    measured at 0.297s of an 0.88s run -- a third of the total, most of it
    interpreter startup that the parent has already paid. Forking from a parent
    that has pytest imported skips it.

    Safe despite the child importing the whole project: the child gets its own
    address space, so nothing it imports reaches the parent, and the parent stays
    clean for the mutation forks that follow.
    """
    read_fd, write_fd = os.pipe()
    pid = os.fork()

    if pid == 0:
        os.close(read_fd)
        code = CHILD_CRASHED
        try:
            os.chdir(cwd)
            os.environ.update(env_updates)
            # A spawned `python -m pytest` child would apply PYTHONPATH at
            # interpreter startup; this child skipped that startup by being
            # forked instead, so it must apply it here or its imports silently
            # diverge from the subprocess path's. Without this, an -E-pinned
            # parent (the self-mutation rig, spike Finding 4) forks a coverage
            # pass that imports the runner's installed copy rather than the
            # PYTHONPATH target -- and measures the wrong tree.
            pythonpath = os.environ.get("PYTHONPATH", "")
            if pythonpath:
                sys.path[:0] = [p for p in pythonpath.split(os.pathsep) if p]
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, 1)
            os.dup2(devnull, 2)

            import pytest

            code = int(pytest.main(args))
        except BaseException:
            code = CHILD_CRASHED
        finally:
            with contextlib.suppress(OSError):
                os.write(write_fd, bytes([min(code, 255)]))
            os._exit(0)

    os.close(write_fd)
    deadline = time.monotonic() + timeout
    try:
        while True:
            waited, _ = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                payload = os.read(read_fd, 1)
                return payload[0] if payload else CHILD_CRASHED
            if time.monotonic() > deadline:
                _kill(pid)
                return None
            time.sleep(0.005)
    finally:
        os.close(read_fd)


def run_warm_session(
    project_dir: str | os.PathLike[str],
    cov_args: list[str],
    timeout: float,
    concurrency: int,
    build_jobs: Callable[[WarmSessionEvidence], list[Job]],
    apply_swap: Callable[[Mutant], None],
    probe_args: list[str] | None = None,
    probes: int = 0,
    on_result: Callable[[int, Status, float, str | None], None] | None = None,
    extra_args: Iterable[str] = (),
    env_updates: dict[str, str] | None = None,
) -> WarmSessionOutcome | None:
    """One suite run that both builds the coverage map and warms the process.

    Previously these were two separate full runs of the test suite: a coverage
    pass in one fork, then a priming run inside the warm host. On the benchmark
    workload that was 0.275s and 0.15s of an 0.79s total -- over half the run,
    spent executing the same tests twice.

    They are the same work, so this does it once. The host runs the suite under
    coverage, sends back what it observed, and waits. The parent reads the
    coverage data, checks the baseline is green, builds the line->test map,
    decides which tests each mutant needs, and sends the jobs back. The host
    then forks a grandchild per mutant from a process where every test module is
    already imported.

    Args:
        project_dir: project root; the host chdirs here.
        cov_args: pytest arguments for the instrumented baseline run.
        timeout: seconds before one mutant is called TIMEOUT.
        concurrency: how many grandchildren run at once.
        build_jobs: called in the PARENT with the baseline evidence; returns the
            ``(mutant, selected_tests)`` jobs to run. May raise, in which case
            the host is torn down and the exception propagates.
        apply_swap: called in each grandchild to apply its mutation.
        probe_args: pytest arguments for the extra unmutated probe runs.
        probes: how many probe runs to make.
        on_result: called as ``(index, status, test_seconds, child_output_tail)``
            the moment each mutant finishes, so a run killed mid-flight has
            already reported what it knew. `child_output_tail` is the captured
            child output on the statuses that carry evidence, None elsewhere.
        extra_args: pytest arguments every run shares, including each mutant's.
        env_updates: variables set only in the warm host's own process, before its
            instrumented run. The caller's own environment is never modified.

    Returns:
        A :class:`WarmSessionOutcome`, or None if the host could not complete --
            so the caller falls back rather than reporting results it did not
            actually produce.
    """
    jobs_read, jobs_write = os.pipe()
    jobs_write_closed = False
    status_read, status_write = os.pipe()
    pid = os.fork()

    if pid == 0:
        os.close(jobs_write)
        os.close(status_read)
        _warm_session_host(
            project_dir,
            cov_args,
            timeout,
            concurrency,
            apply_swap,
            jobs_read,
            status_write,
            probe_args,
            probes,
            extra_args,
            env_updates,
        )

    os.close(jobs_read)
    os.close(status_write)
    try:
        try:
            size = int.from_bytes(_read_exactly(status_read, 8), "big")
            baseline: WarmSessionEvidence = pickle.loads(
                _read_exactly(status_read, size)
            )
        except (EOFError, OSError, pickle.UnpicklingError):
            return None

        jobs = build_jobs(baseline)
        payload = pickle.dumps(jobs)
        os.write(jobs_write, len(payload).to_bytes(8, "big"))
        os.write(jobs_write, payload)
        os.close(jobs_write)
        jobs_write_closed = True

        statuses: list[Status | None] = [None] * len(jobs)
        tails: dict[int, str | None] = {}
        child_seconds = 0.0
        child_wall_seconds = 0.0
        done = 0
        while done < len(jobs):
            try:
                frame = _read_exactly(status_read, _FRAME_SIZE)
            except EOFError:
                return None
            index = int.from_bytes(frame[:4], "big")
            status = _STATUS_BY_CODE.get(frame[4], "SUSPICIOUS")
            test_seconds = int.from_bytes(frame[5:9], "big") / 1_000_000
            child_wall = int.from_bytes(frame[9:13], "big") / 1_000_000
            try:
                tail_len = int.from_bytes(_read_exactly(status_read, 2), "big")
                tail = (
                    _read_exactly(status_read, tail_len).decode(
                        "utf-8", errors="replace"
                    )
                    if tail_len
                    else None
                )
            except EOFError:
                return None
            statuses[index] = status
            tails[index] = tail
            child_seconds += test_seconds
            child_wall_seconds += child_wall
            done += 1
            if on_result is not None:
                on_result(index, status, test_seconds, tail)
        # Every index in range(len(jobs)) was assigned exactly once by the loop
        # above, so no `None` placeholder survives -- safe to narrow the type.
        return WarmSessionOutcome(
            jobs,
            cast("list[Status]", statuses),
            child_seconds,
            child_wall_seconds,
            tails,
        )
    finally:
        if not jobs_write_closed:
            os.close(jobs_write)
        os.close(status_read)
        _kill(pid)


def _warm_session_host(
    project_dir: str | os.PathLike[str],
    cov_args: list[str],
    timeout: float,
    concurrency: int,
    apply_swap: Callable[[Mutant], None],
    jobs_read: int,
    status_write: int,
    probe_args: list[str] | None,
    probes: int,
    extra_args: Iterable[str] = (),
    env_updates: dict[str, str] | None = None,
) -> None:
    try:
        os.chdir(project_dir)
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)

        began = time.perf_counter()
        import pytest

        from .baseline import OutcomeRecorder

        # Everything up to here is the host becoming ready to run anything:
        # the fork, the chdir, and importing pytest if the parent had not
        # already. Reported separately because "warm-session startup" is one of
        # the phases the profiling taxonomy names, and it is the one a reader
        # most expects to be large and most often is not.
        startup = time.perf_counter() - began

        # Everything reachable at this point was inherited from the parent --
        # moonbuggy's own modules, pytest, coverage -- and none of it is
        # garbage. Freezing it here, rather than only before the forks, keeps
        # the collections the coverage run itself triggers from walking it.
        _freeze_heap()

        # The probes are unmutated runs whose only job is to disagree with the
        # coverage run, so nothing about them depends on it. Started here, in
        # a sibling process, they run alongside it instead of after it.
        probe_pid, probe_read = _start_probe_child(probe_args or cov_args, probes)

        runs: list[dict[str, str]] = []
        recorder = OutcomeRecorder()
        # The host is a forked child, so this reaches the instrumented run (and
        # the grandchildren forked after it) but never the caller's environment.
        os.environ.update(env_updates or {})
        coverage_began = time.perf_counter()
        pytest.main(cov_args, plugins=[recorder])
        coverage_seconds = time.perf_counter() - coverage_began
        runs.append(dict(recorder.outcomes))

        # Only whatever the probe has not already finished is on the critical
        # path, which is what this interval measures. It is the probe's cost
        # to the run, not the probe's duration.
        probe_began = time.perf_counter()
        runs += _collect_probe_runs(
            probe_pid, probe_read, probe_args or cov_args, probes
        )
        probe_seconds = time.perf_counter() - probe_began

        evidence: WarmSessionEvidence = {
            "runs": runs,
            "startup": startup,
            "coverage_seconds": coverage_seconds,
            "probe_seconds": probe_seconds,
        }
        payload = pickle.dumps(evidence)
        os.write(status_write, len(payload).to_bytes(8, "big"))
        os.write(status_write, payload)

        # While the jobs are in flight, the parent is reading the
        # coverage data and planning -- 3.5ms to 21ms in which this process
        # used to do nothing at all. Neither of the next two things needs the
        # jobs, so they happen in that window instead of after it.
        #
        # The node ids come from the recorder rather than from the parent's
        # line map, and the two cannot disagree in the direction that matters:
        # the map's tests are the coverage contexts unioned with exactly these
        # outcomes, so this is a superset of anything selection can ask for,
        # which is the property the collection step depends on.
        mutant_config = prebuild_mutant_config(
            (*extra_args, *_faulthandler_timeout(timeout))
        )
        mutant_session = (
            None
            if mutant_config is None
            else precollect(
                mutant_config,
                (
                    node
                    for node in runs[0]
                    if "::" in node and not node.endswith("::<collection>")
                ),
                (*extra_args, *_faulthandler_timeout(timeout)),
            )
        )

        size = int.from_bytes(_read_exactly(jobs_read, 8), "big")
        jobs: list[Job] = pickle.loads(_read_exactly(jobs_read, size))

        # Read every module under mutation once, here, so the grandchildren
        # inherit the text instead of each opening the file for itself. The
        # host is the only place this can pay off -- see srcio._SOURCE_CACHE.
        from pathlib import Path

        from .codeswap import index_modules
        from .srcio import prewarm

        modules = {mutant.module for mutant, _ in jobs}
        prewarm(modules)
        # Same argument, for finding the module to swap: see index_modules.
        # The paths are spelled exactly as `runner._apply_in_place` will ask
        # for them -- resolved, relative to the project root this host has
        # already chdir'd to -- because a spelling mismatch here is an index
        # miss, and an index miss is a `sys.modules` rescan per grandchild.
        index_modules({str(Path(module).resolve()) for module in modules})
        # The config and the collection were built above, while the parent was
        # still planning. Only these two needed the jobs.
        #
        # Last, so the frozen generation includes everything above.
        _freeze_heap()

        def emit(
            index: int,
            status: Status,
            test_seconds: float,
            child_wall: float,
            child_output_tail: str | None,
        ) -> None:
            # One streamed result: the 13-byte frame the parent reads, then a
            # 2-byte tail length and the tail itself. Empty for the statuses
            # that carry no evidence, and never None inside the frame --
            # absence is spelled with a zero length, so framing stays uniform.
            encoded = (
                child_output_tail.encode("utf-8")
                if child_output_tail is not None and status in _TAIL_STATUSES
                else b""
            )
            _write_all(
                status_write,
                index.to_bytes(4, "big")
                + bytes([_CODE_BY_STATUS[status]])
                + _micros(test_seconds)
                + _micros(child_wall)
                + len(encoded).to_bytes(2, "big")
                + encoded,
            )

        _fork_grandchildren(
            jobs,
            timeout,
            concurrency,
            apply_swap,
            emit,
            (*extra_args, *_faulthandler_timeout(timeout)),
            mutant_config,
            mutant_session,
        )
    except BaseException:
        pass
    finally:
        os._exit(0)


def _run_probes(args: list[str], probes: int) -> list[dict[str, str]]:
    """`probes` unmutated runs of the suite, each recording its own outcomes."""
    import pytest

    from .baseline import OutcomeRecorder

    runs = []
    for _ in range(probes):
        recorder = OutcomeRecorder()
        pytest.main(args, plugins=[recorder])
        runs.append(dict(recorder.outcomes))
    return runs


def _start_probe_child(args: list[str], probes: int) -> tuple[int, int]:
    """Fork a sibling of the coverage run to do the flakiness probes.

    The probe exists to catch a test whose outcome varies between two
    unmutated runs. Nothing about it depends on the coverage run:
    it needs no instrumentation, reads none of the coverage run's output, and
    its own output is one ``{node_id: outcome}`` mapping per run. Running it
    after the coverage run therefore put a full extra suite execution on the
    critical path for no reason other than that both wanted the same process
    -- 6.8-8.6% of wall clock in the profile, on every shape.

    Here it gets its own process and runs alongside. It pays for that with a
    cold-ish start: forked before the coverage run, it imports and collects
    the test modules itself rather than inheriting them. That is more total
    work and less wall clock, which is the trade worth making on a machine
    with cores to spare.

    Correctness is unchanged and arguably strengthened. The probe compares
    outcomes across separate runs, and separate *processes* is a strictly
    weaker assumption about shared state than the same process was.

    Args:
        args: pytest arguments for one probe run.
        probes: how many probe runs to make; 0 forks nothing.

    Returns:
        ``(pid, read_fd)``, or ``(0, -1)`` when there is nothing to probe or
        the fork failed -- in which case the caller runs the probes inline.
    """
    if probes < 1:
        return 0, -1
    try:
        read_fd, write_fd = os.pipe()
        pid = os.fork()
    except OSError:
        return 0, -1

    if pid == 0:
        os.close(read_fd)
        try:
            payload = pickle.dumps(_run_probes(args, probes))
            os.write(write_fd, len(payload).to_bytes(8, "big"))
            os.write(write_fd, payload)
        except BaseException:
            pass
        finally:
            os._exit(0)

    os.close(write_fd)
    return pid, read_fd


def _collect_probe_runs(
    pid: int, read_fd: int, args: list[str], probes: int
) -> list[dict[str, str]]:
    """Read what the probe child observed, or run the probes here if it failed.

    The fallback is not decoration. A probe that silently produced nothing
    would mean no test was ever compared against itself, and the flakiness
    guarantee would be quietly gone -- a flaky test would then be reported as
    a mutant's SURVIVED or KILLED depending on the day. Losing the child costs
    the wall clock this optimisation was saving, and nothing else.
    """
    if pid == 0:
        return _run_probes(args, probes)
    try:
        size = int.from_bytes(_read_exactly(read_fd, 8), "big")
        runs: list[dict[str, str]] = pickle.loads(_read_exactly(read_fd, size))
    except (EOFError, OSError, pickle.UnpicklingError):
        runs = _run_probes(args, probes)
    finally:
        os.close(read_fd)
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, 0)
    return runs


def _freeze_heap() -> None:
    """Move everything imported so far out of the garbage collector's reach.

    `pytest.main` calls `gc.collect()` twice on its way out, from the
    unraisable-exception plugin's unconfigure hook. In a warm host that has
    imported pytest, coverage and the entire suite, a collection walks ~25000
    tracked objects and costs about 1.1ms -- and every grandchild pays it,
    for objects it inherited and cannot have changed.

    `gc.freeze()` moves the current heap into a permanent generation that
    collection skips. Objects the mutant's own tests allocate are still
    tracked and still collected, so the unraisable plugin keeps working on
    the only garbage that can say anything about this mutant. Called after
    the priming run and the two prewarms, so it captures as much as possible,
    and before the first fork, so every grandchild inherits the frozen heap.

    Not free of consequence, and the consequence is bounded: a reference cycle
    created *before* this point will never be collected in a grandchild, so a
    `__del__` on one of those will not run. Those are the host's own
    infrastructure objects -- pytest's, coverage's, the suite's at import time
    -- none of which the mutation has touched.

    Measured on the slow-tests workload: 18.2ms to 13.2ms per mutant run.
    """
    import gc

    gc.freeze()


def _read_exactly(fd: int, size: int) -> bytes:
    chunks = b""
    while len(chunks) < size:
        chunk = os.read(fd, size - len(chunks))
        if not chunk:
            raise EOFError("warm host pipe closed early")
        chunks += chunk
    return chunks


# One batched reply record from the warm host: a 1-byte status code, a 2-byte
# stderr-tail length, and that many bytes of tail. Same content as a streamed
# frame, minus what the batched caller does not read; the parent parses these
# out of one growing buffer because a partial record can arrive at any chunk
# boundary.
_RECORD_HEADER_SIZE = 3


def _parse_status_records(
    buf: bytearray, statuses: list[Status | None], tails: list[str | None]
) -> None:
    """Pop whole status records off the front of the warm host's reply buffer.

    Args:
        buf: the bytes read so far, consumed in place.
        statuses: appended to in arrival order, which is job order -- the host
            writes one record per job, sequentially.
        tails: an out-list sized like the jobs, filled by the same index as
            the statuses are appended to.
    """
    offset = 0
    while len(buf) - offset >= _RECORD_HEADER_SIZE:
        tail_len = int.from_bytes(buf[offset + 1 : offset + 3], "big")
        end = offset + _RECORD_HEADER_SIZE + tail_len
        if len(buf) < end:
            break
        statuses.append(_STATUS_BY_CODE.get(buf[offset], "SUSPICIOUS"))
        tails[len(statuses) - 1] = (
            bytes(buf[offset + _RECORD_HEADER_SIZE : end]).decode(
                "utf-8", errors="replace"
            )
            if tail_len
            else None
        )
        offset = end
    if offset:
        del buf[:offset]


def run_warm_batch(
    project_dir: str | os.PathLike[str],
    jobs: list[Job],
    timeout: float,
    concurrency: int,
    warm_args: list[str],
    apply_swap: Callable[[Mutant], None],
    child_output_tail: list[str | None] | None = None,
) -> list[Status] | None:
    """Run mutants from a process that has already imported the test suite.

    The expensive part of a mutant run is not the tests -- it is importing the
    test modules, rewriting their asserts and collecting them, which a
    fork-per-mutant pays every single time (~90ms against ~12ms for pytest.main
    in a process where that work is done).

    So this forks ONE warm host, has it run the suite once to get everything
    imported, and then forks a grandchild per mutant from that warm state. Each
    grandchild mutates in place with codeswap and runs only its own tests.

    The warm host is a child, never the parent: it imports the whole project,
    and the parent has to stay clean so the import-hook fallback path still
    works for anything codeswap cannot handle.

    Args:
        project_dir: the project root; the host chdirs here.
        jobs: the ``(mutant, selected_tests)`` pairs to run.
        timeout: seconds before one grandchild is called TIMEOUT.
        concurrency: how many grandchildren run at once.
        warm_args: pytest arguments for the host's priming run.
        apply_swap: called in each grandchild to apply its mutation.
        child_output_tail: an out-list sized like the jobs, filled with the captured
            child stderr on the statuses that carry evidence. None skips the
            bookkeeping; the host still drains, for the same reason as every
            parent here.

    Returns:
        the statuses in job order, or None when the host could not complete --
            so the caller falls back to the cold path rather than reporting
            results it did not produce.
    """
    read_fd, write_fd = os.pipe()
    pid = os.fork()

    if pid == 0:
        os.close(read_fd)
        _warm_host(
            project_dir, jobs, timeout, concurrency, warm_args, apply_swap, write_fd
        )

    os.close(write_fd)
    deadline = time.monotonic() + timeout * max(1, len(jobs))
    statuses: list[Status | None] = []
    tails: list[str | None] = [None] * len(jobs)
    buf = bytearray()
    try:
        while len(statuses) < len(jobs):
            chunk = os.read(read_fd, 65536)
            if not chunk:
                break
            buf += chunk
            _parse_status_records(buf, statuses, tails)
            if time.monotonic() > deadline:
                break
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, 0)
    finally:
        os.close(read_fd)

    if len(statuses) < len(jobs):
        return None  # Warm host died; caller falls back to the cold path.
    if child_output_tail is not None:
        child_output_tail[:] = tails
    return [cast(Status, status) for status in statuses]


_STATUS_BY_CODE: dict[int, Status] = {
    0: "SURVIVED",
    1: "KILLED",
    2: "TIMEOUT",
    3: "SUSPICIOUS",
    5: "KILLED_BY_ERROR",
    # Not a status the user ever sees. It means the grandchild could not apply
    # its mutation in place, so nothing was measured and the mutant has to be
    # re-run on the cold path. Reporting SUSPICIOUS instead -- which is what
    # happened before this existed -- turns a fixable internal limitation into
    # a finding about the user's code. One benchmark run produced 315 of them
    # library that way.
    4: "UNAPPLIED",
}
_CODE_BY_STATUS: dict[Status, int] = {v: k for k, v in _STATUS_BY_CODE.items()}

# One streamed result: a 4-byte job index, a 1-byte status code, 4 bytes of
# in-child test microseconds, and 4 bytes of total child microseconds as the
# host saw them. Both times are needed to separate "running the tests" from
# "getting a process ready to run them": children overlap, so the difference
# per child is the only way to attribute the two without double counting.
# Indexed rather than positional because grandchildren finish out of order, and
# 4 bytes for the index rather than 2 because a large project really can
# exceed 65535 mutants.
_FRAME_SIZE = 13


def _warm_host(
    project_dir: str | os.PathLike[str],
    jobs: list[Job],
    timeout: float,
    concurrency: int,
    warm_args: list[str],
    apply_swap: Callable[[Mutant], None],
    write_fd: int,
) -> None:
    try:
        os.chdir(project_dir)
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)

        import pytest

        # One full run to import every test module, rewrite its asserts and
        # populate pytest's caches. Every grandchild inherits all of it.
        pytest.main(warm_args)

        from .codeswap import index_modules

        index_modules()
        _freeze_heap()

        tails: list[str | None] = [None] * len(jobs)
        statuses = _fork_grandchildren(
            jobs,
            timeout,
            concurrency,
            apply_swap,
            extra_args=_faulthandler_timeout(timeout),
            tails=tails,
        )
        for status, tail in zip(statuses, tails, strict=True):
            encoded = (tail or "").encode("utf-8")
            _write_all(
                write_fd,
                bytes([_CODE_BY_STATUS[status]])
                + len(encoded).to_bytes(2, "big")
                + encoded,
            )
    except BaseException:
        pass
    finally:
        os._exit(0)


def _operator_dispatch_rank() -> dict[str, int]:
    """Map each operator name to its cost rank, cheapest first.

    The C2 "failing-fast" ordering key: dispatch cheap operators before
    expensive ones so that, on a project where operator cost actually varies,
    the cheap high-signal mutants are the first to occupy the concurrency pool
    and the first to report. Cost is the same three coarse buckets
    `moonbuggy operators` reports, so the ordering is opinionated but honest:
    exactly the ordering the tool already advertises, applied to scheduling.

    Built once -- the operator set is fixed for the life of the process. An
    empty dict means "no ordering": dispatch falls back to job order, which is
    the prior behaviour and is identical in every output artifact either way,
    because statuses are keyed by job index, never by dispatch position.

    Returns:
        operator name -> cost rank, where a smaller rank is cheaper. An
        operator missing from the map (it cannot happen inside one version,
        since generation and dispatch read the same registry) sorts last.
    """
    try:
        from .operators import COSTS, describe_operators

        return {info.name: COSTS.index(info.cost) for info in describe_operators()}
    except Exception:
        # No operator metadata -> a stable no-op ordering. An ordering that
        # could not be built must not be able to misorder a real dispatch.
        return {}


def _cheap_first_order(jobs: list[Job], cost_rank: dict[str, int]) -> list[int]:
    """Job indices in dispatch order: cheap operators first, ties stable.

    Args:
        jobs: the queued jobs.
        cost_rank: operator name -> rank from :func:`_operator_dispatch_rank`.

    Returns:
        the job indices in dispatch order. Equal-cost jobs keep their caller
        order (stable), and a job whose operator is absent from `cost_rank`
        sorts last rather than first -- the conservative direction, since this
        ordering only ever decides which concurrency slot runs an isolated
        process. An empty `cost_rank` returns identity (job order).
    """
    if not cost_rank:
        return list(range(len(jobs)))
    worst = len(cost_rank)
    return sorted(
        range(len(jobs)),
        key=lambda i: cost_rank.get(jobs[i].mutant.operator, worst),
    )


def _fork_grandchildren(
    jobs: list[Job],
    timeout: float,
    concurrency: int,
    apply_swap: Callable[[Mutant], None],
    emit: Callable[[int, Status, float, float, str | None], None] | None = None,
    extra_args: Iterable[str] = (),
    config: object | None = None,
    session: object | None = None,
    tails: list[str | None] | None = None,
) -> list[Status]:
    """Fork one grandchild per job, at most `concurrency` at a time.

    Args:
        jobs: the ``(mutant, selected_tests)`` pairs to run.
        timeout: seconds before one grandchild is called TIMEOUT.
        concurrency: how many grandchildren run at once.
        apply_swap: called in each grandchild to apply its mutation.
        emit: if given, called as ``(index, status, test_seconds, child_wall,
            child_output_tail)`` as each grandchild is reaped, so results can be
            streamed rather than batched at the end. `child_wall` is measured
            here rather than in the child, because it has to include the fork
            itself; `child_output_tail` is the captured stderr on the statuses that
            carry evidence, None elsewhere.
        extra_args: pytest arguments every grandchild's run shares.
        config: a pytest `Config` built once in the caller, for each grandchild
            to run its own copy of. None means build one per grandchild, the
            way `pytest.main` does. See :func:`prebuild_mutant_config`.
        session: a `Session` whose collection was performed once in the caller,
            for each grandchild to filter to its own node ids. None means
            collect per grandchild. See :func:`precollect`.
        tails: an out-list sized like the returned statuses, filled with the
            captured stderr on the statuses that carry evidence. Used by the
            batched caller (:func:`_warm_host`); the streaming one gets the
            same data through `emit` instead. None skips that bookkeeping --
            the drain still runs, since only the parent can keep the capture
            pipe from blocking the child.

    Returns:
        the statuses, in job order. Dispatch order is cheap operators first
        (:func:`_operator_dispatch_rank`); because each grandchild is an
        isolated process and statuses are keyed by job index, the schedule is
        invisible to every result artifact.
    """
    statuses: list[Status | None] = [None] * len(jobs)
    # C2 failing-fast ordering: cheap operators first. Only which concurrency
    # slot runs which *isolated* grandchild changes -- statuses are keyed by
    # the original index below, so no record can move, and the parent's result
    # stream is reassembled by index regardless of schedule.
    diag_enabled = bool(os.environ.get(_TEARDOWN_DIAG_ENV))
    pending = [
        (index, jobs[index])
        for index in _cheap_first_order(jobs, _operator_dispatch_rank())
    ]
    running: dict[int, tuple[int, int, float, float, _ChildTaps]] = {}

    while pending or running:
        while pending and len(running) < concurrency:
            index, (mutant, selected) = pending.pop(0)
            read_fd, write_fd = os.pipe()
            taps = _ChildTaps()
            out_write, err_write = taps.open()
            if diag_enabled:
                os.environ["MOONBUGGY_DIAG_FORK_AT"] = repr(time.perf_counter())
            pid = os.fork()
            if pid == 0:
                os.close(read_fd)
                _grandchild(
                    mutant,
                    selected,
                    apply_swap,
                    write_fd,
                    taps,
                    extra_args,
                    config,
                    session,
                )
            os.close(write_fd)
            os.close(out_write)
            os.close(err_write)
            running[pid] = (
                index,
                read_fd,
                time.monotonic() + timeout,
                time.monotonic(),
                taps,
            )

        for pid, (index, read_fd, deadline, forked_at, taps) in list(running.items()):
            try:
                waited, raw_status = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                waited = pid
                raw_status = 0
            if waited == pid:
                status, test_seconds = _status_from(read_fd)
                tail = taps.take() if status in _TAIL_STATUSES else None
                if status in _TAIL_STATUSES:
                    tail = _with_signal_note(tail, raw_status)
                statuses[index] = status
                if tails is not None:
                    tails[index] = tail
                os.close(read_fd)
                del running[pid]
                if emit is not None:
                    emit(
                        index, status, test_seconds, time.monotonic() - forked_at, tail
                    )
            elif time.monotonic() > deadline:
                _kill(pid)
                # Evidence written before the kill is still in the pipes.
                tail = taps.take()
                statuses[index] = "TIMEOUT"
                if tails is not None:
                    tails[index] = tail
                os.close(read_fd)
                del running[pid]
                if emit is not None:
                    emit(
                        index,
                        "TIMEOUT",
                        float(timeout),
                        time.monotonic() - forked_at,
                        tail,
                    )

        if running:
            for _, (_, _, _, _, taps) in running.items():
                taps.drain()
            time.sleep(0.002)

    # Every index in range(len(jobs)) is assigned exactly once, above, before
    # the loop that reads `running` can exit -- safe to narrow the type.
    return cast("list[Status]", statuses)


# Exit code for "the mutation could not be applied in this process".
COULD_NOT_APPLY = 71


def _grandchild(
    mutant: Mutant,
    selected: Iterable[str],
    apply_swap: Callable[[Mutant], None],
    write_fd: int,
    taps: "_ChildTaps",
    extra_args: Iterable[str] = (),
    config: object | None = None,
    session: object | None = None,
) -> None:
    code = CHILD_CRASHED
    micros = 0
    diag_fork_at = float(os.environ.get("MOONBUGGY_DIAG_FORK_AT", 0.0) or 0.0)
    entered = swapped = imported = tested = time.perf_counter()
    try:
        # Capture first: a swap that fails tracebacks on stderr, and that
        # traceback is exactly the evidence #126 asks to keep. The taps wire
        # fd 1 and fd 2 to the warm host's pipes.
        taps.adopt_in_child()
        # Same rewire _child does: fresh fd-wrappers, so the warm host's
        # buffered-but-unwritten output can never be flushed into this
        # grandchild's capture by pytest's own startup or the exit flush.
        _rewire_child_streams()
        if (config is not None or session is not None) and _release_inherited_capture(
            config, session
        ):
            # The host's prebuilt/precollected pytest objects carried capture
            # managers that hold fd 1 and 2 -- captured in the HOST, so every
            # suspend/resume/pop they make from here drags this child's fds
            # back to the host's pre-fork state and the run's output pops out
            # to it, unrecorded. They are now pytest's null capture; put the
            # taps back over the fds the release left.
            taps.reassert_in_child()
        try:
            apply_swap(mutant)
        except BaseException:
            # Distinguished from every other failure on purpose: this one is
            # recoverable by running the mutant coldly, and the parent can only
            # know to do that if the child says which failure it was.
            code = COULD_NOT_APPLY
            raise
        swapped = time.perf_counter()
        import pytest

        imported = time.perf_counter()

        began = time.perf_counter()
        if config is None:
            _KILL_REASON.reset()
            code = int(
                pytest.main(
                    _mutant_args(selected, extra_args, False),
                    plugins=[_KILL_REASON],
                )
            )
        elif session is None:
            code = int(_run_prebuilt(config, selected))
        else:
            # pytest's per-test faulthandler timer writes to the fd the
            # session's config dup'd at configure time -- in the warm host,
            # i.e. its devnull. Point it at this child's fd 2 (the capture
            # tap), so a hung test's dump lands in the captured output.
            _retarget_faulthandler(session)
            code = int(_run_precollected(config, session, selected))
        # Measured inside the child so the parent can separate the cost of
        # running the tests from the cost of getting a process ready to run
        # them — that split is what the profiling work measures. Without this
        # split, "per-mutant fork" and
        # "in-child test execution" are one indivisible bucket, which is
        # exactly the bucket the optimisation question is about.
        micros = int((time.perf_counter() - began) * 1_000_000)
        tested = time.perf_counter()
    except BaseException:
        if code != COULD_NOT_APPLY:
            code = CHILD_CRASHED
        # The grandchild's own account of its crash, onto the captured stderr.
        # Pre-#126 this was silence; it prints to the pipe (never the host's
        # terminal, guarded by `wired`) and is evidence only. The UNAPPLIED
        # case is retried coldly and carries no tail, so its traceback is
        # deliberately not printed.
        if code != COULD_NOT_APPLY and taps.wired:
            with contextlib.suppress(BaseException):
                import traceback

                traceback.print_exc()
    finally:
        # Flush the streams before the exit that skips atexit: pytest's report
        # -- which a failing test's captured stderr folds into -- sits in a
        # stream buffer here, and os._exit would drop it. Both the fresh
        # wrappers _rewire_child_streams installed and the inherited objects a
        # prebuilt config's terminal writer may still write through.
        with contextlib.suppress(BaseException):
            sys.stdout.flush()
            sys.stderr.flush()
            for stream in (sys.__stdout__, sys.__stderr__):
                # Both are None when nothing is bound to them; flushing one
                # that is is what pushes pytest's terminal-writer output into
                # the capture pipes before os._exit drops it.
                if stream is not None:
                    stream.flush()
        with contextlib.suppress(OSError):
            os.write(write_fd, _child_payload(code, micros))
            if diag_fork_at:
                _teardown_diag_record(
                    diag_fork_at,
                    entered,
                    swapped,
                    imported,
                    tested,
                    time.perf_counter(),
                    micros / 1_000_000,
                )
        os._exit(0)


# One child result: the pytest exit code plus how long pytest.main took, in
# microseconds. Four bytes covers 71 minutes, well past any per-mutant timeout.
_CHILD_PAYLOAD_SIZE = 5


def _child_payload(code: int, micros: int) -> bytes:
    return bytes([min(code, 255)]) + _micros(micros / 1_000_000)


def _micros(seconds: float) -> bytes:
    """Seconds as 4 big-endian bytes of microseconds, saturating at 71 minutes."""
    return min(max(int(seconds * 1_000_000), 0), 0xFFFFFFFF).to_bytes(4, "big")


# Tag-gated diagnostic for the h33 child-teardown hypothesis. When the env var
# names a file, every warm-session grandchild appends one JSON line naming where
# its wall time went; the parent records when it forked each child so the
# fork-to-first-statement gap is measurable too. Off by default and free when
# off -- the same contract profiling.py documents for itself.
_TEARDOWN_DIAG_ENV = "MOONBUGGY_TEARDOWN_DIAG"
# Set immediately before each `os.fork` in the warm host when the diagnostic is
# on, so the forked grandchild can measure how long the fork plus its own resume
# took. Read-only for the child; the host overwrites it before the next fork.
_DIAG_FORK_AT = 0.0


def _teardown_diag_record(
    fork_at: float,
    entered: float,
    swapped: float,
    imported: float,
    tested: float,
    wrote: float,
    test_seconds: float,
) -> None:
    """Append one grandchild's teardown decomposition to the diagnostic file.

    All timestamps are `time.perf_counter` values from the same clock the fork
    was stamped on, so every delta is exact. Best-effort: a diagnostic that
    could fail a mutant run would be worse than no diagnostic.

    Args:
        fork_at: when the warm host called `os.fork` for this grandchild.
        entered: first statement inside `_grandchild`.
        swapped: after `apply_swap` returned.
        imported: after the pytest import resolved.
        tested: after the test run returned.
        wrote: after the result payload was written to the status pipe.
        test_seconds: the same in-child test duration the payload carries.
    """
    path = os.environ.get(_TEARDOWN_DIAG_ENV)
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as diag:
            diag.write(
                json.dumps(
                    {
                        "pid": os.getpid(),
                        "fork_to_entry_us": int((entered - fork_at) * 1_000_000),
                        "swap_us": int((swapped - entered) * 1_000_000),
                        "import_us": int((imported - swapped) * 1_000_000),
                        "test_us": int((tested - imported) * 1_000_000),
                        "report_write_us": int((wrote - tested) * 1_000_000),
                        "test_seconds": test_seconds,
                    }
                )
                + "\n"
            )
    except OSError:
        pass


def run_batch(
    project_dir: str | os.PathLike[str],
    jobs: list[Job],
    timeout: float,
    install_mutation: Callable[[Mutant], None],
    concurrency: int,
    extra_args: Iterable[str] = (),
    child_output_tail: list[str | None] | None = None,
) -> list[Status]:
    """Run many mutants concurrently, one forked child each.

    Mutants are independent by construction -- each child gets its own address
    space and its own mutation, and none of them write to the project -- so
    they parallelise with no coordination at all. Serial forking left most of
    the machine idle.

    Args:
        project_dir: the project root; each child chdirs here.
        jobs: the ``(mutant, selected_tests)`` pairs to run.
        timeout: seconds before one child is called TIMEOUT.
        install_mutation: called in each child to apply its mutation.
        concurrency: how many children run at once.
        extra_args: pytest arguments every child's run shares.
        child_output_tail: an out-list sized like the returned statuses, filled with
            the captured child output on the statuses that carry evidence
            (None elsewhere). None skips capture bookkeeping; the drain still
            runs, since only the parent can keep the pipe from blocking the
            child.

    Returns:
        the statuses in the order the jobs were given, regardless of the order
            children finish.
    """
    statuses: list[Status | None] = [None] * len(jobs)
    pending = list(enumerate(jobs))
    running: dict[int, tuple[int, int, float, _ChildTaps]] = {}
    # The same hang-dump args every child here gets; see the helper.
    mutant_extra_args = (*extra_args, *_faulthandler_timeout(timeout))

    while pending or running:
        while pending and len(running) < concurrency:
            index, (mutant, selected) = pending.pop(0)
            read_fd, write_fd = os.pipe()
            taps = _ChildTaps()
            out_write, err_write = taps.open()
            pid = os.fork()
            if pid == 0:
                os.close(read_fd)
                _child(
                    project_dir,
                    mutant,
                    selected,
                    install_mutation,
                    write_fd,
                    taps,
                    mutant_extra_args,
                )
            os.close(write_fd)
            os.close(out_write)
            os.close(err_write)
            running[pid] = (index, read_fd, time.monotonic() + timeout, taps)

        for pid, (index, read_fd, deadline, taps) in list(running.items()):
            try:
                waited, raw_status = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                waited = pid
                raw_status = 0
            if waited == pid:
                status, _ = _status_from(read_fd)
                statuses[index] = status
                if child_output_tail is not None:
                    tail = taps.take() if status in _TAIL_STATUSES else None
                    if status in _TAIL_STATUSES:
                        tail = _with_signal_note(tail, raw_status)
                    child_output_tail[index] = tail
                os.close(read_fd)
                del running[pid]
            elif time.monotonic() > deadline:
                _kill(pid)
                statuses[index] = "TIMEOUT"
                if child_output_tail is not None:
                    # Evidence written before the kill is still in the pipes.
                    child_output_tail[index] = taps.take()
                os.close(read_fd)
                del running[pid]

        if running and pending is not None:
            for _, (_, _, _, taps) in running.items():
                taps.drain()
            time.sleep(0.002)

    # Every index in range(len(jobs)) is assigned exactly once, above, before
    # the loop that reads `running` can exit -- safe to narrow the type.
    return cast("list[Status]", statuses)


def _parent(
    pid: int,
    read_fd: int,
    taps: "_ChildTaps",
    timeout: float,
    child_output_tail: list[str | None] | None,
) -> Status:
    deadline = time.monotonic() + timeout
    try:
        while True:
            waited, raw_status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                status, _ = _status_from(read_fd)
                if child_output_tail is not None:
                    tail = taps.take() if status in _TAIL_STATUSES else None
                    if status in _TAIL_STATUSES:
                        tail = _with_signal_note(tail, raw_status)
                    child_output_tail[0] = tail
                return status
            if time.monotonic() > deadline:
                _kill(pid)
                # Evidence written before the kill is still in the pipes:
                # take() drains them before reading EOF, so a hang keeps its
                # last words.
                if child_output_tail is not None:
                    child_output_tail[0] = taps.take()
                return "TIMEOUT"
            taps.drain()
            time.sleep(0.005)
    finally:
        os.close(read_fd)


def _status_from(read_fd: int) -> tuple[Status, float]:
    """Read one child's result. Returns (status, in-child test seconds).

    An empty payload means the child never reached its own `finally` -- a test
    that called `os._exit`, or a signal. There is no exit code to read and no
    honest confident status to give, which is what SUSPICIOUS is for.
    """
    payload = os.read(read_fd, _CHILD_PAYLOAD_SIZE)
    if not payload:
        return "SUSPICIOUS", 0.0

    code = payload[0]
    seconds = (
        int.from_bytes(payload[1:5], "big") / 1_000_000
        if len(payload) >= _CHILD_PAYLOAD_SIZE
        else 0.0
    )
    if code == PYTEST_OK:
        return "SURVIVED", seconds
    if code == PYTEST_TESTS_FAILED:
        return "KILLED", seconds
    if code == TESTS_ERRORED:
        return "KILLED_BY_ERROR", seconds
    if code == COULD_NOT_APPLY:
        return "UNAPPLIED", seconds
    return "SUSPICIOUS", seconds


# ── Child output capture ────────────────────────────────────────────────────
# Issue #126: a child's stderr used to be silenced with /dev/null, so a crashed
# or hung mutant was undiagnosable after the fact. Every forked child now gets
# BOTH fds 1 and 2 pointed at pipes the PARENT holds, and the parent's reap
# loop -- the one it is already running -- drains them into bounded buffers.
#
# The pipe (not a temp file, not an in-child buffer) is the load-bearing
# choice: a temp file is unreachable after a timeout kill (the fd lived in the
# child), and an in-child buffer dies with the child. The pipe keeps whatever
# was written in the kernel buffer, which the parent can read after reaping.
# Because the parent drains continuously, a child cannot block on a full pipe
# -- so capture changes no verdict, only adds evidence.
#
# Both streams, and why stdout is not a bonus: pytest's own capture points the
# TEST's fds at its private temp files while a test runs, and a mutant that
# fails a test has its stderr folded into pytest's report -- which pytest then
# writes to stdout. A stderr-only pipe would come back empty on exactly the
# verdicts (#126's SUSPICIOUS and KILLED_BY_ERROR) whose evidence pytest
# captured out of reach. So the tail carries both, each labelled, each bounded.
#
# The buffer keeps the LAST `_TAIL_LIMIT` bytes per stream per child. The
# bounds hold for any suite size: one pair of buffers per running child (never
# more than the concurrency limit at once) and one tail per finished mutant,
# and tails are transported only for statuses a reader would act on.
#
# 8192 rather than something tiny because the tail must be able to hold a
# whole pytest-faulthandler stack dump -- a hung child's hang location is
# the FIRST frames of the dump, and a last-N buffer that starts mid-dump
# cuts exactly those. A dump is frames x ~90 bytes; one pytest run stacks
# about forty of them. The worst case is a suite where every mutant crashes
# or hangs: one combined tail per result (16 KB) held for the run -- 160 MB
# of evidence on a 10k-mutant project, bounded, and only on statuses a
# reader would act on.
_TAIL_STATUSES = frozenset(("SUSPICIOUS", "TIMEOUT", "KILLED_BY_ERROR"))
_TAIL_LIMIT = 8192
_STDERR_READ_CHUNK = 8192
_STDERR_TAIL_LIMIT = _TAIL_LIMIT  # runner's subprocess path shares the bound


class _ChildTap:
    """A bounded last-N capture of one forked child's output stream.

    One instance per stream per running child, owned by the parent. The
    child's fd is dup2'd onto the pipe's write end; the parent drains the read
    end from its reap loop and keeps only the last `_TAIL_LIMIT` bytes.
    Capture is strictly evidence: every operation is best-effort and nothing
    here can fail a run, raise in the parent, or change a status.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self._read_fd: int | None = None
        self._write_fd: int | None = None
        # Child-side only: which fd this stream took over, and the pipe write
        # end it is served by (kept open, closed by os._exit). The parent's
        # copy of this object never touches either -- it only ever reads.
        self._target_fd: int | None = None
        self._child_write_fd: int | None = None

    def open(self) -> int:
        """Create the capture pipe and make its read end non-blocking.

        Returns:
            the write end, for the child branch to dup2 onto its fd. The
                parent closes its copy immediately after the fork, so no later
                child inherits it and every child's EOF arrives on schedule.
        """
        read_fd, write_fd = os.pipe()
        os.set_blocking(read_fd, False)
        self._read_fd = read_fd
        self._write_fd = write_fd
        return write_fd

    def adopt_in_child(self, target_fd: int) -> None:
        """Child side: dup2 the capture pipe onto `target_fd`.

        Runs in the child's own address space, on the copy of this object the
        fork inherited. Best-effort on every call: a capture that could not be
        wired leaves the child's fd wherever it was rather than failing the
        run. Closing the read end here is what lets the parent's drain see EOF
        promptly once the child exits.

        Args:
            target_fd: the child fd (1 or 2) this stream takes over.
        """
        if self._read_fd is not None:
            with contextlib.suppress(OSError):
                os.close(self._read_fd)
            self._read_fd = None
        write_fd = self._write_fd
        if write_fd is not None:
            # The write end stays open and is remembered: `_release_inherited_
            # capture` below restores pytest's inherited fd state, which is
            # behind the taps, and `reassert` points this fd back here. An
            # extra open copy of the write end cannot delay the parent's EOF:
            # os._exit closes every fd the child holds.
            with contextlib.suppress(OSError):
                os.dup2(write_fd, target_fd)
                self._write_fd = None
                self._target_fd = target_fd
                self._child_write_fd = write_fd

    def reassert(self) -> None:
        """Child side, after the inherited capture was released.

        `_release_inherited_capture` suspends the capture managers the warm
        host built, and a suspend dup2's each manager's saved fd back over its
        target -- the host's own devnull or temp files, behind the taps. This
        puts the tap back, and `_ChildTaps.reassert_in_child` rewires the
        stream objects over the result. Best-effort: a reassert that fails
        leaves the child writing wherever the release left it, which costs
        evidence, never a status.
        """
        target_fd = self._target_fd
        write_fd = self._child_write_fd
        if target_fd is None or write_fd is None:
            return
        with contextlib.suppress(OSError):
            os.dup2(write_fd, target_fd)

    @property
    def wired(self) -> bool:
        """Whether the child-side dup2 happened. A crash traceback printed to
        this stream is captured only if it did; before that, printing would
        leak to the parent's terminal, so callers keep the child silent."""
        return self._write_fd is None

    def drain(self) -> None:
        """Move whatever arrived into the bounded buffer. Never blocks.

        Safe to call from the reap loop every tick: a quiet pipe costs one
        EAGAIN, a closed one one EOF, and an OSError is swallowed as a capture
        failure, never as a run failure. Keeps only the tail, so a child that
        floods its output cannot grow the parent's memory.
        """
        fd = self._read_fd
        if fd is None:
            return
        try:
            while True:
                chunk = os.read(fd, _STDERR_READ_CHUNK)
                if not chunk:
                    break  # EOF: child gone; later drains stay cheap.
                self._buf += chunk
                del self._buf[: max(len(self._buf) - _TAIL_LIMIT, 0)]
        except BlockingIOError:
            pass
        except OSError:
            with contextlib.suppress(OSError):
                os.close(fd)
            self._read_fd = None

    def take(self) -> str | None:
        """The captured tail, drained and decoded, then discarded.

        Returns:
            the last `_TAIL_LIMIT` bytes of the stream, decoded leniently (a
                replacement character at a truncation boundary is honest for
                diagnostic evidence), or None when the child wrote nothing.
                After this the tap is spent: the buffer is cleared, so a second
                take cannot replay what the first already delivered.
        """
        if self._read_fd is not None:
            self.drain()
            with contextlib.suppress(OSError):
                os.close(self._read_fd)
            self._read_fd = None
        if not self._buf:
            return None
        text = self._buf[-_TAIL_LIMIT:].decode("utf-8", errors="replace")
        self._buf.clear()
        return text.strip() or None


class _ChildTaps:
    """Both of one forked child's output streams, captured and combined.

    The pair a parent holds per running child: stdout (fd 1 -- pytest's
    report, which is where a failing test's captured stderr lands) and stderr
    (fd 2 -- everything the child wrote outside pytest's own capture). One
    object per child keeps every fork call site shaped like it was before
    #126: one capture object, one adopt call, one take.
    """

    def __init__(self) -> None:
        self.out = _ChildTap()
        self.err = _ChildTap()
        self.wired = False

    def open(self) -> tuple[int, int]:
        """Create both capture pipes.

        Returns:
            ``(stdout write end, stderr write end)``, for the child branch to
                dup2 onto fds 1 and 2. The parent closes both copies right
                after the fork.
        """
        return self.out.open(), self.err.open()

    def adopt_in_child(self) -> None:
        """Child side: wire fd 1 and fd 2 to the capture pipes.

        Best-effort on every call: a capture that could not be wired leaves
        the child's fds wherever they were rather than failing the run.
        """
        self.out.adopt_in_child(1)
        self.err.adopt_in_child(2)
        self.wired = self.out.wired or self.err.wired

    def drain(self) -> None:
        """Drain both streams. Never blocks; see `_ChildTap.drain`."""
        self.out.drain()
        self.err.drain()

    def reassert_in_child(self) -> None:
        """Child side: put fd 1 and 2 back on the taps after a release.

        Runs right after `_release_inherited_capture`, whose suspend side
        effect is restoring the warm host's own fd state over the taps. The
        stream objects are rewired too, because a released manager's suspend
        is exactly the moment the fresh wrappers from `_rewire_child_streams`
        became wrappers over the WRONG fd.
        """
        self.out.reassert()
        self.err.reassert()
        _rewire_child_streams()

    def take(self) -> str | None:
        """Both captured tails, drained, decoded, labelled, then discarded.

        Returns:
            the captured output with each non-empty stream under its own
                ``[stdout]`` / ``[stderr]`` heading, so a reader knows which
                channel of the child said what -- or None when the child wrote
                nothing on either. After this the taps are spent.
        """
        out = self.out.take()
        err = self.err.take()
        if not out and not err:
            return None
        parts = []
        if err:
            parts.append("[stderr]\n" + err)
        if out:
            parts.append("[stdout]\n" + out)
        return "\n".join(parts)


# ── Signal notes (#125) ─────────────────────────────────────────────────────
# A child killed by a signal never writes its payload -- an empty pipe is all
# `_status_from` sees, and it can only answer SUSPICIOUS. The wait status the
# reaping waitpid returns DOES name the signal, so the reap site turns it into
# one labelled line appended to the evidence tail that already travels with
# SUSPICIOUS/TIMEOUT/KILLED_BY_ERROR. Deliberately tail text, not a new
# killreason token and not a new JSONL field: the killreason vocabulary is a
# frozen contract (docs/contracts/killreason-v1.md) and the tail is documented
# diagnostic evidence, so the signal reaches the reader through a channel that
# already exists on record schema 5.


def _signal_note(signum: int) -> str:
    """The one-line note that names the signal that killed a child.

    Args:
        signum: the signal number, as `os.WTERMSIG` reports it (or the
            negated `returncode` the subprocess path sees).

    Returns:
        a ``[signal]`` line in the tail's own heading style, so `explain`
            and any reader of the JSONL tail see it alongside the stream
            sections it annotates.
    """
    return f"[signal] terminated by {signal.Signals(signum).name} ({signum})"


def _note_from_waitstatus(raw_status: int) -> str | None:
    """The signal note for a reaped child's wait status, or None.

    Args:
        raw_status: the second element `os.waitpid` returned, not yet
            decoded.

    Returns:
        `_signal_note` when the child died from a signal, None when it
            exited -- an exit code is already visible to `_status_from`, so
            there is nothing to add.
    """
    if os.WIFSIGNALED(raw_status):
        return _signal_note(os.WTERMSIG(raw_status))
    return None


def _with_signal_note(tail: str | None, raw_status: int) -> str | None:
    """Append the signal note to an evidence tail.

    The note goes LAST, not first: `moonbuggy show` prints the tail's final
    lines, and a full-size tail would scroll a leading note off exactly the
    screen a reader is looking at.

    Args:
        tail: the captured tail as `_ChildTaps.take` built it, or None when
            the child wrote nothing.
        raw_status: the reaped wait status.

    Returns:
        the tail with the `[signal]` line appended, the note alone when the
            child died silently, or the unchanged tail when it exited.
    """
    note = _note_from_waitstatus(raw_status)
    if note is None:
        return tail
    return f"{tail}\n{note}" if tail else note


def _write_all(fd: int, payload: bytes) -> None:
    """Write every byte, so a full pipe cannot silently truncate a frame.

    Frames carrying a stderr tail are no longer single atomic writes, and a
    partial write would desynchronise the parent's framing. A blocking fd
    resumes where the last write stopped; the reader is always draining, so
    this terminates.

    Args:
        fd: the pipe to write to.
        payload: the bytes to write in full.
    """
    view = memoryview(payload)
    while view:
        view = view[os.write(fd, view) :]


def _kill(pid: int) -> None:
    """Terminate a hung child and reap it, so a timeout leaves no zombie."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            return
        for _ in range(100):
            try:
                if os.waitpid(pid, os.WNOHANG)[0] == pid:
                    return
            except ChildProcessError:
                return
            time.sleep(0.01)
