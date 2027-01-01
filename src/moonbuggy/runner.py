"""The fast path: apply each mutant in memory, run only its covering tests.

Both speed levers of the design meet here. Coverage-guided selection decides
WHICH tests run; the in-memory import hook decides HOW the mutation is
applied. Neither writes a mutated file to disk.

One process per mutant. That is not merely convenient -- it is what makes the
xdist story work without any cross-process state, since the mutant's identity
travels in the environment and every worker installs it independently. On the
warm path it is one host process plus one grandchild per mutant, which keeps
the same isolation.

`run_session` is the primary entry point and the one the CLI calls for a normal
run: it does the coverage pass and the mutant runs in a single warm process.
`run_mutants` is the fallback for when forking is unavailable or xdist workers
were asked for.

The whole reported status vocabulary is settled here: `SKIPPED` (suppressed),
`SUSPICIOUS` (a flaky test in the selection) and `NO_COVERAGE` (nothing selected)
without running anything, and `KILLED`, `KILLED_BY_ERROR`, `SURVIVED` and
`TIMEOUT` from the mutant's own process. See :data:`moonbuggy.forkserver.Status`
for what a process can decide and :data:`ResultStatus` for what can reach a
:class:`Result`.
"""

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypedDict, cast

from . import forkserver, profiling
from .baseline import BaselineError, probe_env
from .baseline import check as check_baseline
from .cache import ResultCache
from .forkserver import (
    _TAIL_LIMIT,  # noqa: PLC2701  # private-by-convention, shared tail bound
    Job,
    Status,
    WarmSessionEvidence,
    _with_signal_note,  # noqa: PLC2701  # private-by-convention, shared tail text
)
from .inmemory import install
from .killreason import (
    ASSERTION_FAILED,
    EXECUTION_CRASH,
    FLAKY_PROBE,
    TEST_ERRORED,
    TESTS_ERRORED,
    KillReasonCode,
)
from .mutant import Mutant
from .plugin import MUTANT_ENV_VAR
from .profiling import Profiler

# Deferred to avoid importing coverage_pass (and, transitively, the coverage
# package) at module load for callers that never take the warm-session path --
# `run_session` already imports it lazily at runtime for the same reason. Only
# the type is needed here.
if TYPE_CHECKING:
    from .coverage_pass import LineMap
    from .linemap_cache import LineMapCache

PYTEST_OK = 0
PYTEST_TESTS_FAILED = 1

# Warm-grandchild assertion handling: a warm grandchild does not need
# assertion rewriting.
# The host was never asked the same question, and the answer is the same for a
# different reason: rewriting exists to build an introspected failure message,
# and moonbuggy reads exit codes and per-test outcomes and never shows a user
# an assertion message. A plain `assert` still raises `AssertionError` and
# still fails the test; the rewritten bytecode's entire product is discarded.
#
# Coverage is measured over the source directory, never the tests, so nothing
# about how the test files compile can reach the line->test map.
#
# Placed ahead of the caller's own `--pytest-arg` values, so a project that
# sets its own `--assert` still wins -- same ordering rule as above.
_PLAIN_ASSERT = ("--assert=plain",)

# Almost always a forkserver.Status. SKIPPED and NO_COVERAGE are added to the
# union because `run_one` and `_plan` settle mutants to them directly -- a
# suppressed mutant and one no test reaches are both decided here, before any
# process starts, so forkserver never produces either. UNAPPLIED stays in the
# union as a belt-and-braces honesty: both warm paths are now supposed to
# scrub it (`run_session` via `_rerun_unapplied`, `_run_forked_batch` via the
# shared `_rerun_cold`; see the contract documented on forkserver.Status), so
# no UNAPPLIED should ever reach a Result -- but an alias that claimed
# otherwise would type away the one status whose presence means an internal
# contract broke, rather than letting it surface.
ResultStatus = Status | Literal["SKIPPED", "NO_COVERAGE"]


@dataclass(frozen=True)
class Result:
    """One mutant's outcome, before it becomes a report record."""

    mutant: Mutant
    status: ResultStatus
    tests_run: int
    duration: float
    nearest_test: str | None = None
    from_cache: bool = False
    killreason: KillReasonCode | None = None
    """Why this mutant was killed, or None when it was not. One of the
    :class:`~moonbuggy.killreason.KillReasonCode` enumeration
    (``assertion_failed``, ``test_errored``, ``execution_crash``,
    ``flaky_probe``), or ``None`` for any status where the reason does not
    apply -- survivors, timeouts, uncovered lines and skipped mutants. A JSONL
    consumer comparing two records compares this token directly; it is never
    free-text.

    Added with record schema 4. On a schema-3 record read from an older file
    it is ``None``, because no older version could have written it."""
    child_output_tail: str | None = None
    """The captured tail of the child's output, on the statuses where the
    child produced evidence a later reader would need: SUSPICIOUS, TIMEOUT and
    KILLED_BY_ERROR. Both streams, each labelled -- pytest's own capture
    folds a failing test's stderr into its report, which pytest writes to
    stdout, so a stderr-only tail would be empty on exactly the verdicts a
    reader would act on. None everywhere else, and None is honest when the
    child wrote nothing -- this is captured evidence, never verdict input,
    and a broken child gets the same status with or without it.

    Attached only at the forkserver boundary, so every runner path (warm
    session, warm batch, cold fork, subprocess) fills it the same way. Added
    with record schema 5; the cache stores it, so a fully cached run's output
    matches a cold run's."""
    """Runtime metadata, deliberately kept OUT of the JSONL record: a fully
    cached run's output must match a cold run's, and a field that
    differs by definition would defeat that check."""


class Plan(TypedDict):
    """Mutants split into already-settled and still-needing-a-process.

    See :func:`_plan`.
    """

    results: dict[int, Result]
    keys: dict[int, str]
    to_run: list[tuple[int, Mutant, list[str]]]


class RunSessionState(TypedDict, total=False):
    """Shared state threaded through `run_session`'s warm-host callbacks.

    `total=False` because it is built up field by field inside `build_jobs`
    rather than constructed all at once -- every field is present by the time
    anything reads it, but the dict genuinely does not have all three keys for
    part of `run_session`'s body.
    """

    flaky: set[str]
    linemap: "LineMap"
    plan: Plan


def run_mutants(
    project_dir: str | os.PathLike[str],
    mutants: list[Mutant],
    linemap: "LineMap",
    timeout: float = 30,
    python: str | None = None,
    xdist_workers: int = 0,
    cache: ResultCache | None = None,
    use_fork: bool | None = None,
    jobs: int | None = None,
    flaky: Iterable[str] = (),
    on_result: Callable[[Result], None] | None = None,
    extra_args: Iterable[str] = (),
) -> list[Result]:
    """Run every mutant against its selected tests.

    Args:
        project_dir: the project root.
        mutants: every mutant to consider, in report order.
        linemap: the line to covering-tests map.
        timeout: seconds before one mutant is called TIMEOUT.
        python: interpreter to use for the subprocess path.
        xdist_workers: pytest-xdist workers within each mutant's run; asking
            for any opts out of the warm session, which needs one process.
        cache: a :class:`~moonbuggy.cache.ResultCache`, or None.
        use_fork: force the fork path on or off; None picks the fast one.
        jobs: how many mutants to run concurrently.
        flaky: test node ids whose outcome is not reproducible; mutants selecting one
            are settled SUSPICIOUS rather than run.
        on_result: called with each :class:`Result` as it is settled.
        extra_args: pytest arguments to add to every run.

    Returns:
        a list of :class:`Result`, one per mutant, in the input order. Each
        status is one of KILLED, KILLED_BY_ERROR, SURVIVED, TIMEOUT,
        SUSPICIOUS, SKIPPED or NO_COVERAGE; UNAPPLIED never reaches a
        Result -- `_run_forked_batch` scrubs it coldly, exactly as
        `run_session` does (see :func:`_rerun_cold`).
    """
    project_dir = Path(project_dir)
    python = python or sys.executable

    # Forking is the fast path and the default where it exists. xdist needs real
    # subprocesses, so asking for workers opts out.
    if use_fork is None:
        use_fork = forkserver.available() and not xdist_workers
    if jobs is None:
        # Leave a core for the parent and whatever else the machine is doing.
        jobs = max(1, (os.cpu_count() or 2) - 1)
    # One collection answers resolvability for every id selection can ask
    # about, before the path is chosen: the serial path runs fresh processes
    # and needs its own throwaway pytest, the warm fork path gets the same
    # service from precollect -- but either way the SAME filter must bound
    # the selection, or a verdict would depend on --jobs (NO_COVERAGE on one
    # side of the split, SUSPICIOUS on the other).
    union = linemap.all_tests()
    resolvable = _resolve_ids(project_dir, python, union, timeout)
    if resolvable is not None:
        dropped = sorted(set(union) - resolvable)
        if dropped:
            forkserver.warn_dropped_ids(dropped)

    if use_fork:
        forkserver.warm_up()
        return _run_forked_batch(
            project_dir,
            mutants,
            linemap,
            timeout,
            cache,
            jobs,
            flaky,
            on_result,
            resolvable=resolvable,
        )

    results = []
    for mutant in mutants:
        result = run_one(
            project_dir,
            mutant,
            linemap,
            timeout,
            python,
            xdist_workers,
            cache,
            use_fork,
            flaky,
            resolvable=resolvable,
        )
        results.append(result)
        if on_result is not None:
            on_result(result)
    return results


def _run_forked_batch(
    project_dir: str | os.PathLike[str],
    mutants: list[Mutant],
    linemap: "LineMap",
    timeout: float,
    cache: ResultCache | None,
    concurrency: int,
    flaky: Iterable[str] = (),
    on_result: Callable[[Result], None] | None = None,
    resolvable: frozenset[str] | None = None,
) -> list[Result]:
    """Resolve cache hits and trivial cases first, then fork the rest in parallel.

    `resolvable` filters selection before the plan is built, so the cold-fork
    fallback (`forkserver.run_batch`'s children run plain `pytest.main` with
    the plan's ids) cannot see an id pytest would refuse -- the warm batch
    absorbs those in its own precollect, but a fallback run must reach the
    same verdicts, not SUSPICIOUS for a mutant whose resolvable tests were
    dragged down by a stale id.
    """
    plan = _plan(project_dir, mutants, linemap, cache, flaky, resolvable=resolvable)
    results, keys, to_run = plan["results"], plan["keys"], plan["to_run"]
    if on_result is not None:
        for result in results.values():
            on_result(result)

    if to_run:
        started = time.perf_counter()
        jobs_for_fork = [Job(mutant, selected) for _, mutant, selected in to_run]

        # Warm path first: one host imports the suite, grandchildren mutate in
        # place. Falls back to cold forks if the host dies or any mutation
        # cannot be applied in place -- never silently, since an unapplied
        # mutation reports a false SURVIVED. Import-time-only mutants always
        # refuse in place (see `_apply_in_place`), so the UNAPPLIED statuses
        # they produce are scrubbed into cold forks rather than leaked into
        # results -- the same contract `run_session`'s `_rerun_unapplied`
        # already honours.
        tails: list[str | None] = [None] * len(to_run)
        statuses = forkserver.run_warm_batch(
            project_dir,
            jobs_for_fork,
            timeout,
            concurrency,
            _warm_up_args(project_dir, linemap),
            _apply_in_place,
            child_output_tail=tails,
        )
        if statuses is None:
            cold_tails: list[str | None] = [None] * len(to_run)
            statuses = forkserver.run_batch(
                project_dir,
                jobs_for_fork,
                timeout,
                _apply_in_child,
                concurrency,
                child_output_tail=cold_tails,
            )
            tails = cold_tails
        else:
            # Same scrub, same tails contract: the cold rerun's captured
            # output must land in the batch's tails list, keyed by the same
            # job index, or a KILLED_BY_ERROR cold rerun loses its evidence.
            tail_map: dict[int, str | None] = dict(enumerate(tails))
            statuses = _rerun_cold(
                project_dir,
                jobs_for_fork,
                statuses,
                timeout,
                concurrency,
                tails=tail_map,
            )
            tails = [tail_map[i] for i in range(len(to_run))]
        # Wall clock is shared across concurrent children, so per-mutant duration
        # is an average rather than a measurement. Recorded as such instead of
        # pretending to a precision forking does not allow.
        share = (time.perf_counter() - started) / len(to_run)
        for (index, mutant, selected), status, tail in zip(
            to_run, statuses, tails, strict=True
        ):
            results[index] = Result(
                mutant,
                status,
                len(selected),
                share,
                nearest_test=sorted(selected)[0] if status == "SURVIVED" else None,
                killreason=_killreason_for(status),
                child_output_tail=tail,
            )
            if on_result is not None:
                on_result(results[index])

    if cache is not None:
        for index, result in results.items():
            # Suppressed mutants have no key: they never consult the cache, so
            # storing them would only add entries nothing ever reads.
            if index in keys and not result.from_cache:
                cache.put(
                    keys[index],
                    {
                        "status": result.status,
                        "tests_run": result.tests_run,
                        "nearest_test": result.nearest_test,
                        "child_output_tail": result.child_output_tail,
                    },
                )

    return [results[index] for index in range(len(mutants))]


def run_one(
    project_dir: str | os.PathLike[str],
    mutant: Mutant,
    linemap: "LineMap",
    timeout: float,
    python: str,
    xdist_workers: int = 0,
    cache: ResultCache | None = None,
    use_fork: bool = False,
    flaky: Iterable[str] = (),
    outcomes: str | os.PathLike[str] | None = None,
    resolvable: frozenset[str] | None = None,
) -> Result:
    """Run one mutant against its selected tests.

    The serial path, used when forking is unavailable or when xdist workers
    were requested. `run_mutants` is the entry point that chooses between
    this and the parallel one.

    Args:
        project_dir: the project root.
        mutant: the mutant to run.
        linemap: the line to covering-tests map.
        timeout: seconds before this mutant is called TIMEOUT.
        python: interpreter to use for the subprocess path.
        xdist_workers: pytest-xdist workers within this mutant's run.
        cache: a :class:`~moonbuggy.cache.ResultCache`, or None.
        use_fork: whether to fork rather than spawn a subprocess.
        flaky: test node ids whose outcome is not reproducible.
        outcomes: a file for this run's per-test outcomes, or None. Only the
            subprocess path can produce them -- a forked child reports one
            exit-code byte and nothing else -- so asking for outcomes turns
            forking off, said here rather than left as a file that silently
            never appears.
        resolvable: the node ids pytest is known to resolve, or None when
            that is unknown. Given a set, selection keeps only ids in it: an
            id the coverage map recorded that pytest can no longer resolve
            would exit 4 and read SUSPICIOUS, taking the mutant's resolvable
            tests down with it. See :func:`_resolve_ids`.

    Returns:
        A :class:`Result`, whose status is one of KILLED, KILLED_BY_ERROR,
        SURVIVED, TIMEOUT, SUSPICIOUS, SKIPPED or NO_COVERAGE.
    """
    if outcomes is not None:
        use_fork = False
    if mutant.suppressed:
        return Result(mutant, "SKIPPED", 0, 0.0)

    selected = sorted(linemap.select_for(mutant))
    if resolvable is not None:
        selected = [node_id for node_id in selected if node_id in resolvable]
    nearest = selected[0] if selected else None

    if set(flaky).intersection(selected):
        return Result(mutant, "SUSPICIOUS", len(selected), 0.0, killreason=FLAKY_PROBE)

    if cache is not None:
        key = cache.key_for(mutant, project_dir, selected)
        hit = cache.get(key)
        if hit is not None:
            return Result(
                mutant,
                # CacheRecord.status is plain str because the cache is JSON on
                # disk, not a value this process just computed -- ResultCache
                # never validates it against the status vocabulary. It only
                # ever holds what a previous run's `cache.put` wrote here
                # (both call sites below pass `result.status`), so trusting it
                # matches the code's existing behaviour rather than adding a
                # new runtime check.
                cast(ResultStatus, hit["status"]),
                tests_run=hit["tests_run"],
                duration=0.0,
                nearest_test=hit["nearest_test"],
                from_cache=True,
                killreason=_killreason_for(cast(ResultStatus, hit["status"])),
                # .get, not indexing: the cache never validates what it loads,
                # and a record this version's bump missed is not a reason to
                # raise.
                child_output_tail=hit.get("child_output_tail"),
            )

    if not selected:
        # No test executes this line. Nothing can kill the mutant, so there is
        # nothing to run -- but it is still a finding (an untested line), not an
        # exclusion, so it is NO_COVERAGE rather than SKIPPED.
        #
        # It is not SURVIVED either, which is what it used to be. A survivor
        # means tests ran and none objected, so the fix is a stronger
        # assertion; this means no test was even selected, so the fix is to
        # write one -- or to find out why selection missed the test that does
        # cover it. Same exit code, different work, so a different word.
        # `_plan` settles the same case identically on the batch path.
        result = Result(mutant, "NO_COVERAGE", 0, 0.0, nearest_test=None)
    else:
        started = time.perf_counter()
        if use_fork:
            tail_box: list[str | None] = [None]
            status = forkserver.run_in_fork(
                project_dir, mutant, selected, timeout, _apply_in_child, tail_box
            )
            child_output_tail = tail_box[0]
        else:
            status, child_output_tail = _run_pytest(
                project_dir,
                mutant,
                selected,
                timeout,
                python,
                xdist_workers,
                outcomes,
            )
        result = Result(
            mutant,
            status,
            tests_run=len(selected),
            duration=time.perf_counter() - started,
            nearest_test=nearest if status == "SURVIVED" else None,
            killreason=_killreason_for(status),
            child_output_tail=child_output_tail,
        )

    if cache is not None:
        cache.put(
            key,
            {
                "status": result.status,
                "tests_run": result.tests_run,
                "nearest_test": result.nearest_test,
                "child_output_tail": result.child_output_tail,
            },
        )
    return result


def _run_pytest(
    project_dir: str | os.PathLike[str],
    mutant: Mutant,
    selected: list[str],
    timeout: float,
    python: str,
    xdist_workers: int,
    outcomes: str | os.PathLike[str] | None = None,
) -> tuple[Status, str | None]:
    """Run one mutant in a fresh interpreter, as a subprocess.

    Args:
        project_dir: the project root, and pytest's cwd for this run.
        mutant: the mutation to apply in the child.
        selected: the tests to run for this mutant.
        timeout: seconds before the subprocess is killed and TIMEOUT returned.
        python: the interpreter to spawn.
        xdist_workers: pytest-xdist workers within this mutant's run.
        outcomes: a file for this run's per-test outcomes, or None.

    Returns:
        ``(status, child_output_tail)``, the same pair the fork paths produce:
            the tail is the bounded captured child output, labelled per
            stream, on the statuses that carry evidence, None elsewhere --
            including on timeout, where the child's output may not survive the
            kill on every platform rather than being honestly known.
    """
    command = [
        python,
        "-m",
        "pytest",
        *_base_args(project_dir),
        "-p",
        "moonbuggy.plugin",
        # Turns a "tests failed" exit code into TESTS_ERRORED when every
        # failure was a crash rather than an assertion. Registered here as
        # well as in the fork paths so all three runners answer the same
        # question the same way.
        "-p",
        "moonbuggy.killreason",
        # The same hang-dump args the fork paths pass; see the helper there.
        *forkserver._faulthandler_timeout(timeout),
        *selected,
    ]
    if xdist_workers:
        command += ["-n", str(xdist_workers)]
    env = _env_for(project_dir, mutant)
    if outcomes is not None:
        # The same recorder the baseline pass uses. Reusing it means "which
        # tests failed" is answered by the mechanism that already answers
        # "which tests failed" for the red-baseline check, rather than by
        # parsing pytest's human output.
        command += ["-p", "moonbuggy.baseline"]
        env.update(probe_env(outcomes))

    try:
        proc = subprocess.run(
            command,
            cwd=project_dir,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as expired:
        # The mutant made something never terminate. Report it and carry on --
        # one hanging mutant must not take down the run.
        return "TIMEOUT", _child_output_tail(expired.stderr, expired.stdout)

    # getattr, not attribute access: a test double standing in for CompletedProcess
    # need not model the streams; a missing stream is simply no evidence.
    stderr = getattr(proc, "stderr", None)
    stdout = getattr(proc, "stdout", None)
    if proc.returncode == PYTEST_OK:
        return "SURVIVED", None
    if proc.returncode == PYTEST_TESTS_FAILED:
        return "KILLED", None
    if proc.returncode == TESTS_ERRORED:
        return "KILLED_BY_ERROR", _child_output_tail(stderr, stdout)
    if proc.returncode < 0:
        # subprocess encodes a signal death as returncode == -N. pytest never
        # got to its own exit code, which is exactly the shape the fork paths
        # see as an empty payload -- SUSPICIOUS, plus the signal named in the
        # evidence tail (#125). `_kill`'s own SIGTERM/SIGKILL arrives via the
        # TimeoutExpired branch above, so a signal here came from outside.
        return "SUSPICIOUS", _with_signal_note(
            _child_output_tail(stderr, stdout), -proc.returncode
        )
    # pytest could not complete: collection error, internal error, usage error,
    # or nothing collected. Not a clean kill, which is what SUSPICIOUS is for.
    return "SUSPICIOUS", _child_output_tail(stderr, stdout)


def _child_output_tail(stderr_text: object, stdout_text: object) -> str | None:
    """The bounded child-output tail, labelled per stream, or None if empty.

    The fork paths build the same shape in :meth:`moonbuggy.forkserver._ChildTaps.take`;
    this is the subprocess path's copy of it, so a reader cannot tell which
    runner produced a record from the tail's shape.

    Args:
        stderr_text: the child's full stderr, str or bytes, or None.
        stdout_text: the child's full stdout, str or bytes, or None.

    Returns:
        the last `_TAIL_LIMIT` characters of each stream, each under its own
            ``[stderr]`` / ``[stdout]`` heading, or None when the child wrote
            nothing on either. Both are diagnostic evidence, not a protocol.
    """

    def tail_of(text: object) -> str | None:
        if not isinstance(text, str) and not isinstance(text, bytes):
            return None
        if isinstance(text, bytes):
            text = text.decode("utf-8", errors="replace")
        return text[-_TAIL_LIMIT:].strip() or None

    err = tail_of(stderr_text)
    out = tail_of(stdout_text)
    if not err and not out:
        return None
    parts = []
    if err:
        parts.append("[stderr]\n" + err)
    if out:
        parts.append("[stdout]\n" + out)
    return "\n".join(parts)


def run_session(
    project_dir: str | os.PathLike[str],
    mutants: list[Mutant],
    source_dir: str | os.PathLike[str],
    timeout: float = 30,
    cache: ResultCache | None = None,
    jobs: int | None = None,
    probes: int = 1,
    on_result: Callable[[Result], None] | None = None,
    extra_args: Iterable[str] = (),
    linemap_cache: "LineMapCache | None" = None,
) -> "tuple[LineMap, list[Result]]":
    """Coverage pass and mutant execution in a single warm process.

    The two phases run the same test suite, so running them separately meant
    executing it twice -- over half the wall clock on the benchmark workload.
    Here one forked host runs the suite under coverage, and the same host then
    forks a grandchild per mutant with every test module already imported.

    Args:
        project_dir: project root.
        mutants: every mutant to consider, in report order.
        source_dir: directory to measure coverage of.
        timeout: seconds before one mutant is called TIMEOUT.
        cache: a :class:`~moonbuggy.cache.ResultCache`, or None.
        jobs: how many mutants to run concurrently.
        probes: extra unmutated suite runs used to detect flaky tests.
        on_result: called with each :class:`Result` as it is settled, so a run killed
            mid-flight has already emitted what it knew.
        extra_args: pytest arguments to add to every run, baseline and mutant
            alike. A project whose real test command is not bare `pytest` --
            one that needs `--doctest-modules`, say -- is otherwise measured
            against a suite smaller than the one it actually runs, and every
            mutant its doctests would catch is reported as a survivor.
        linemap_cache: a :class:`~moonbuggy.linemap_cache.LineMapCache`, or
            None. When given, a stored map whose key matches this run's
            inputs replaces the coverage pass -- and, with it, the warm
            host's entire reason to run pytest before the forks.

    Returns:
        ``(linemap, results)``. Each result's status is one of KILLED,
        KILLED_BY_ERROR, SURVIVED, TIMEOUT, SUSPICIOUS, SKIPPED or
        NO_COVERAGE; UNAPPLIED never reaches a caller here, because
        `_rerun_unapplied` re-runs those coldly first.

    Raises:
        BaselineError: if the suite is already failing or collects nothing. Falls back
            to the separate cold path when the warm host cannot complete, so a
            host failure costs time rather than correctness.
    """
    from .coverage_pass import (
        coverage_core_env,
        prewarm_reader,
        read_coverage_data,
        run_baseline_pass,
    )

    project_dir = Path(project_dir)
    if jobs is None:
        # One per core, not one fewer. The core held back was for the process
        # doing the holding back -- but on this path the parent is blocked on
        # a pipe and the host is blocked in waitpid for the whole interval the
        # grandchildren are running, so the spare core was spare.
        jobs = os.cpu_count() or 2

    if not forkserver.available():
        linemap, flaky = run_baseline_pass(
            project_dir, source_dir, probes, extra_args=extra_args
        )
        return linemap, run_mutants(
            project_dir,
            mutants,
            linemap,
            timeout,
            cache=cache,
            jobs=jobs,
            flaky=flaky,
            on_result=on_result,
            extra_args=extra_args,
        )

    profiler = profiling.active()
    # Paid once here instead of once in the host and once again in this
    # process after it finishes. See prewarm_reader.
    prewarm_reader()

    # Deliberately NOT calling forkserver.warm_up() here. It imports pytest in
    # the parent so forked children inherit it, which is what the cold path
    # needs -- but the warm host imports pytest itself, and the parent on this
    # path never runs a test.

    with tempfile.TemporaryDirectory() as tmp:
        data_file = Path(tmp) / "coverage-data"
        stored_map: LineMap | None = None
        if linemap_cache is not None:
            # H43: a stored map whose key matches this run's inputs (whole
            # tree plus run fingerprint) replaces the instrumented run's
            # map, not the run itself. The suite still runs in the host once
            # -- the baseline must be observed fresh every run, a failure
            # mode the stored outcomes cannot cover -- but it runs
            # UNinstrumented: no cov plugin, no context tracking, no data
            # file to read back. The map's cost was the instrumentation, not
            # the suite.
            with profiler.span("linemap cache"):
                stored_map = linemap_cache.load(project_dir)
        if stored_map is None:
            os.environ["COVERAGE_FILE"] = str(data_file)
            cov_args = [
                *_base_args(project_dir),
                f"--cov={source_dir}",
                "--cov-context=test",
                "--cov-report=",
                *_PLAIN_ASSERT,
                *extra_args,
            ]
        else:
            cov_args = [*_base_args(project_dir), *_PLAIN_ASSERT, *extra_args]
        probe_args = [
            *_base_args(project_dir),
            "-p",
            "no:cov",
            *_PLAIN_ASSERT,
            *extra_args,
        ]

        state: RunSessionState = {}

        def build_jobs(evidence: WarmSessionEvidence) -> list[Job]:
            """Runs in the PARENT once the host's baseline runs are done."""
            # The host measured these itself, inside the process that did the
            # work; the parent was blocked on a pipe for the whole interval and
            # can only see the sum.
            profiler.add("warm-session startup", evidence.get("startup", 0.0))
            profiler.add(
                "coverage pass" if stored_map is None else "verified baseline",
                evidence.get("coverage_seconds", 0.0),
            )
            # The probe gets its own bucket rather than being folded into the
            # coverage pass. It is the price of the flakiness guarantee,
            # and a phase whose cost is a deliberate trade should be visible
            # as itself when the trade is revisited.
            profiler.add("flaky probe", evidence.get("probe_seconds", 0.0))

            with profiler.span("planning"):
                state["flaky"] = check_baseline(evidence["runs"])
                if stored_map is None:
                    state["linemap"] = read_coverage_data(
                        data_file, project_dir, known_tests=evidence["runs"][0]
                    )
                else:
                    # The stored map's node ids were recorded by the same
                    # pytest run the evidence came from -- its key covers the
                    # whole tree and the fingerprint, so the suite that just
                    # ran is the suite the map was built from. The recorder's
                    # live node ids are unioned in anyway: a test that exists
                    # but covers nothing measured still belongs in the set
                    # `all_tests()` is the last-resort widen for, exactly
                    # as read_coverage_data unions them on the fresh path.
                    state["linemap"] = stored_map.augment_with(evidence["runs"][0])
                check_selection_is_runnable(project_dir, state["linemap"].all_tests())
                state["plan"] = _plan(
                    project_dir, mutants, state["linemap"], cache, state["flaky"]
                )
                if on_result is not None:
                    for result in state["plan"]["results"].values():
                        on_result(result)
                return [
                    Job(mutant, selected)
                    for _, mutant, selected in state["plan"]["to_run"]
                ]

        durations: dict[int, float] = {}

        def stream(
            index: int,
            status: Status,
            test_seconds: float,
            child_output_tail: str | None,
        ) -> None:
            # UNAPPLIED is not a result, it is a request to try again coldly.
            # Emitting it would put a status in the JSONL that no reader has a
            # meaning for.
            if status == "UNAPPLIED":
                durations[index] = test_seconds
                return
            # Recorded whether or not anyone is listening, so the final
            # in-order rewrite carries the same durations the streamed partial
            # file did. The captured stderr needs no such bookkeeping here: it
            # arrives again with the outcome, keyed by the same index.
            durations[index] = test_seconds
            if on_result is None:
                return
            _, mutant, selected = state["plan"]["to_run"][index]
            on_result(
                _result_for(mutant, status, selected, test_seconds, child_output_tail)
            )

        mutants_began = time.perf_counter()
        outcome = forkserver.run_warm_session(
            project_dir,
            cov_args,
            timeout,
            jobs,
            build_jobs,
            _apply_in_place,
            probe_args=probe_args,
            probes=probes,
            on_result=stream,
            extra_args=extra_args,
            env_updates=None if stored_map is not None else coverage_core_env(),
        )
        mutant_wall = time.perf_counter() - mutants_began

    if outcome is None:
        # The host died. Its baseline verdict died with it, so redo the whole
        # thing coldly rather than trusting a half-finished check.
        linemap, flaky = run_baseline_pass(
            project_dir, source_dir, probes, extra_args=extra_args
        )
        return linemap, run_mutants(
            project_dir,
            mutants,
            linemap,
            timeout,
            cache=cache,
            jobs=jobs,
            flaky=flaky,
            on_result=on_result,
            extra_args=extra_args,
        )

    # Named apart from the `jobs` parameter above (concurrency, an int): this
    # is the unpacked `WarmSessionOutcome.jobs`, the per-mutant `Job` list,
    # and the two meanings sharing one name is what mypy is objecting to here.
    run_jobs, statuses, child_seconds, child_wall_seconds, tails = outcome
    statuses = _rerun_unapplied(
        project_dir,
        run_jobs,
        statuses,
        timeout,
        profiler,
        on_result,
        state,
        extra_args,
        tails,
    )

    # The mutant phase's wall clock, split between getting a process ready and
    # running tests in it. Children overlap, so both measured totals exceed the
    # elapsed time and neither can be used directly. Their RATIO is still
    # meaningful, so the real wall clock is divided in that ratio -- an
    # attribution rather than a measurement, which is what profiling.split
    # documents itself as doing.
    already_attributed = sum(
        profiler.totals.get(phase, 0.0)
        for phase in (
            "warm-session startup",
            "coverage pass",
            "verified baseline",
            "linemap cache",
            "flaky probe",
            "planning",
        )
    )
    remaining = max(mutant_wall - already_attributed, 0.0)
    profiler.split(
        "per-mutant fork",
        remaining,
        {
            "in-child test execution": child_seconds,
            "per-mutant fork": max(child_wall_seconds - child_seconds, 0.0),
        },
    )
    profiler.note("mutants_run", len(statuses))

    if linemap_cache is not None:
        # A fresh map from a live instrumented run is exactly what the cache
        # wants to keep. Only the normal path reaches here: when the host
        # died (outcome is None) the fallback returned before this point
        # after re-running everything coldly, so its map is never stored.
        # Either way `state["linemap"]` is a map this run's inputs produced,
        # and the key computed in `store` is those inputs.
        linemap_cache.store(state["linemap"], project_dir)

    assert "linemap" in state  # narrows the TypedDict for the return below
    linemap = state["linemap"]
    return linemap, _assemble(mutants, state["plan"], statuses, cache, durations, tails)


def _rerun_unapplied(
    project_dir: str | os.PathLike[str],
    jobs: list[Job],
    statuses: list[Status],
    timeout: float,
    profiler: Profiler,
    on_result: Callable[[Result], None] | None,
    state: RunSessionState,
    extra_args: Iterable[str] = (),
    tails: dict[int, str | None] | None = None,
) -> list[Status]:
    """Run coldly whatever the warm host could not mutate in place.

    The warm path swaps a mutation into an already-imported module, and that
    cannot always be done -- a decorator has replaced the function object, a
    module-level statement will not re-execute, a class body has already been
    consumed. `codeswap` refuses in those cases rather than guessing, which is
    right, but until this existed the refusal arrived as SUSPICIOUS and read as
    a finding about the user's code. One real-world suite produced 315 of them.

    So they are re-run the slow way instead: a cold fork per mutant, from the
    parent, which has never imported the module under test. That is the path
    the import hook was written for and it handles every one of these shapes.

    Args:
        project_dir: the project root.
        jobs: the ``(mutant, selected_tests)`` pairs the host was given.
        statuses: the statuses it returned, some possibly UNAPPLIED.
        timeout: seconds before one mutant is called TIMEOUT.
        profiler: the active profiler, for the extra phase.
        on_result: streamed-result callback, or None.
        state: the run's shared state, holding the plan.
        extra_args: pytest arguments every run shares.
        tails: the outcome's index -> captured-stderr map, updated in place
            with what the cold rerun captured, so the final results carry the
            retry's evidence rather than the failed swap's.

    Returns:
        The statuses with every UNAPPLIED replaced by a real one.
    """
    retry = [index for index, status in enumerate(statuses) if status == "UNAPPLIED"]
    if not retry:
        return statuses

    profiler.note("rerun_cold", len(retry))
    with profiler.span("cold fallback"):
        statuses = _rerun_cold(
            project_dir, jobs, statuses, timeout, extra_args=extra_args, tails=tails
        )

    for index in retry:
        if on_result is not None:
            _, mutant, selected = state["plan"]["to_run"][index]
            # The rerun's own tail, not the failed swap's: the swap produced
            # no child output, so the honest evidence is what the cold fork
            # printed (None when it said nothing).
            on_result(
                _result_for(
                    mutant,
                    statuses[index],
                    selected,
                    child_output_tail=(tails or {}).get(index),
                )
            )
    return statuses


def _rerun_cold(
    project_dir: str | os.PathLike[str],
    jobs: list[Job],
    statuses: list[Status],
    timeout: float,
    concurrency: int | None = None,
    extra_args: Iterable[str] = (),
    tails: dict[int, str | None] | None = None,
) -> list[Status]:
    """Replace every UNAPPLIED status by a cold fork's verdict for that mutant.

    The shared implementation of the UNAPPLIED contract: a status the warm
    host could not produce -- `codeswap` refused the in-place mutation, or the
    mutant is an import-time-only body the swap cannot reach -- is a request
    to re-measure in a process that imports the module from mutated source.
    Both callers (`_rerun_unapplied` on the warm-session path and
    `_run_forked_batch` on the warm-batch one) must scrub, or UNAPPLIED
    reaches a `Result` and a user sees a status with no meaning.

    Args:
        project_dir: the project root.
        jobs: the ``(mutant, selected_tests)`` pairs, in status order.
        statuses: the warm path's statuses, some possibly UNAPPLIED.
        timeout: seconds before one mutant is called TIMEOUT.
        concurrency: how many cold forks to run at once; defaults to one per
            core but one, matching `_rerun_unapplied`'s historical choice.
        extra_args: pytest arguments every cold run shares.
        tails: the run's index -> captured-output map, updated in place with
            what each cold rerun captured, so the final results carry the
            rerun's evidence rather than the failed swap's (which is none).
            None when the caller does not track tails.

    Returns:
        A copy of `statuses` with every UNAPPLIED replaced by a real one.
    """
    retry = [index for index, status in enumerate(statuses) if status == "UNAPPLIED"]
    if not retry:
        return statuses

    if concurrency is None:
        concurrency = max(1, (os.cpu_count() or 2) - 1)
    forkserver.warm_up()
    cold_tails: list[str | None] = [None] * len(retry)
    cold = forkserver.run_batch(
        project_dir,
        [jobs[index] for index in retry],
        timeout,
        _apply_in_child,
        concurrency,
        extra_args,
        child_output_tail=cold_tails,
    )

    statuses = list(statuses)
    for index, status, tail in zip(retry, cold, cold_tails, strict=True):
        statuses[index] = status
        if tails is not None:
            tails[index] = tail
    return statuses


def _killreason_for(status: ResultStatus, flaky: bool = False) -> KillReasonCode | None:
    """The killreason that corresponds to a status, if any.

    Args:
        status: the verdict.
        flaky: True when the status was settled by the flakiness detector
            rather than by running the mutant, so SUSPICIOUS maps to
            ``flaky_probe`` instead of ``execution_crash``.

    Returns:
        One of the :mod:`moonbuggy.killreason` enumeration, or ``None`` for
        statuses where no reason applies.
    """
    if status == "KILLED":
        return ASSERTION_FAILED
    if status == "KILLED_BY_ERROR":
        return TEST_ERRORED
    if status == "SUSPICIOUS":
        return FLAKY_PROBE if flaky else EXECUTION_CRASH
    return None


def _result_for(
    mutant: Mutant,
    status: Status,
    selected: list[str],
    duration: float = 0.0,
    child_output_tail: str | None = None,
) -> Result:
    return Result(
        mutant,
        status,
        len(selected),
        duration,
        nearest_test=sorted(selected)[0] if status == "SURVIVED" else None,
        killreason=_killreason_for(status),
        child_output_tail=child_output_tail,
    )


def _plan(
    project_dir: str | os.PathLike[str],
    mutants: list[Mutant],
    linemap: "LineMap",
    cache: ResultCache | None,
    flaky: Iterable[str] = (),
    resolvable: frozenset[str] | None = None,
) -> Plan:
    """Split mutants into already-answerable and needs-running, before forking.

    Args:
        project_dir: the project root.
        mutants: every mutant to consider, in report order.
        linemap: the line to covering-tests map.
        cache: a :class:`~moonbuggy.cache.ResultCache`, or None.
        flaky: test node ids whose outcome varied between unmutated runs. A mutant
            selecting one of them cannot be given a confident status, so it is
            settled as SUSPICIOUS without being run at all. Running it
            would produce a KILLED or SURVIVED that means nothing.
        resolvable: the node ids pytest is known to resolve, or None when
            unknown. Given a set, selection keeps only ids in it -- the same
            filter `run_one` applies on the serial path, so a mutant whose
            covering ids have gone stale reads NO_COVERAGE here too instead
            of handing the fork a selection pytest exits 4 on. Filtering
            happens before the cache key is taken, so a cached verdict is
            keyed by the selection that will actually run.

    Returns:
        A dict with `results` (index to settled Result), `keys` (index to
        cache key) and `to_run` (the mutants that still need a process).
    """
    flaky = set(flaky)
    results = {}
    keys = {}
    to_run = []

    for index, mutant in enumerate(mutants):
        if mutant.suppressed:
            results[index] = Result(mutant, "SKIPPED", 0, 0.0)
            continue

        if linemap.selection_reason(mutant) == "import_time":
            # A function body the coverage pass saw execute only at import
            # time. Selection widens it (see `select_for`), and the flag rides
            # the mutant into the warm host's grandchild, where
            # `_apply_in_place` refuses it: the `__code__` swap cannot re-run
            # a call that already happened, and applying it anyway would
            # report a false SURVIVED. The refusal lands as UNAPPLIED, which
            # both warm paths scrub into the cold forks that re-import the
            # module from mutated source and measure the import for real.
            mutant = replace(mutant, import_time_only=True)

        selected = sorted(linemap.select_for(mutant))
        if resolvable is not None:
            # Same filter, same place in the decision order as `run_one`:
            # before the flaky check and the cache key.
            selected = [node_id for node_id in selected if node_id in resolvable]

        if flaky.intersection(selected):
            # Deliberately not cached: the reason for this status is the state
            # of the suite, not the state of the source, so a later run with a
            # fixed test must not be served this answer.
            results[index] = Result(
                mutant,
                "SUSPICIOUS",
                len(selected),
                0.0,
                killreason=FLAKY_PROBE,
            )
            continue

        if cache is not None:
            keys[index] = cache.key_for(mutant, project_dir, selected)
            hit = cache.get(keys[index])
            if hit is not None:
                results[index] = Result(
                    mutant,
                    # See the matching cast in `run_one` above.
                    cast(ResultStatus, hit["status"]),
                    hit["tests_run"],
                    0.0,
                    nearest_test=hit["nearest_test"],
                    from_cache=True,
                    killreason=_killreason_for(cast(ResultStatus, hit["status"])),
                    child_output_tail=hit.get("child_output_tail"),
                )
                continue

        if not selected:
            # The batch path's copy of `run_one`'s no-coverage case; see the
            # reasoning there. A status emitted by only one of the two would be
            # a verdict that depended on `--jobs`.
            results[index] = Result(mutant, "NO_COVERAGE", 0, 0.0, nearest_test=None)
        else:
            to_run.append((index, mutant, selected))

    return {"results": results, "keys": keys, "to_run": to_run}


def _assemble(
    mutants: list[Mutant],
    plan: Plan,
    statuses: list[Status],
    cache: ResultCache | None,
    durations: dict[int, float] | None = None,
    tails: dict[int, str | None] | None = None,
) -> list[Result]:
    durations = durations or {}
    tails = tails or {}
    results = plan["results"]
    for job_index, ((index, mutant, selected), status) in enumerate(
        zip(plan["to_run"], statuses, strict=True)
    ):
        results[index] = _result_for(
            mutant,
            status,
            selected,
            durations.get(job_index, 0.0),
            tails.get(job_index),
        )

    if cache is not None:
        for index, result in results.items():
            if index in plan["keys"] and not result.from_cache:
                cache.put(
                    plan["keys"][index],
                    {
                        "status": result.status,
                        "tests_run": result.tests_run,
                        "nearest_test": result.nearest_test,
                        "child_output_tail": result.child_output_tail,
                    },
                )

    return [results[index] for index in range(len(mutants))]


def _base_args(project_dir: str | os.PathLike[str]) -> list[str]:
    """pytest arguments every moonbuggy-driven run shares.

    `--rootdir` is the important one, and it is here rather than at each call
    site because leaving it off any single run reintroduces the whole bug.

    pytest derives node ids from its rootdir, and infers rootdir by walking
    upwards for a config file. A project checked out inside another project
    that has one -- a monorepo, a vendored dependency -- therefore gets node
    ids relative to the OUTER directory. moonbuggy records those ids in the
    coverage map and hands them back to pytest from the project root, where
    they do not resolve, and every mutant becomes SUSPICIOUS with no
    explanation. Found by running against five real libraries; see
    tests/test_rootdir.py.

    Pinning rootdir to the project under mutation makes every id relative to
    the directory moonbuggy actually runs from.
    """
    return ["-q", "-p", "no:cacheprovider", "--rootdir", str(project_dir)]


# Bytes of node-id argv one collection subprocess may carry. execve's ARG_MAX
# counts the arguments AND the environment together -- about 1 MB on macOS --
# so a coverage map from a very large suite can overflow it outright and raise
# OSError E2BIG out of subprocess.run. The budget is a small fraction of even
# the tightest ceiling, so ordinary suites collect in one subprocess and only
# genuinely enormous ones pay a second.
ARGV_BUDGET = 128 * 1024


def _argv_chunks(ids: list[str], budget: int) -> Iterator[list[str]]:
    """Split `ids` so each chunk's argv bytes stay within `budget`."""
    chunk: list[str] = []
    used = 0
    for node_id in ids:
        size = len(node_id.encode()) + 1  # the argv separator is a byte too
        if chunk and used + size > budget:
            yield chunk
            chunk, used = [], 0
        chunk.append(node_id)
        used += size
    if chunk:
        yield chunk


def _resolve_ids(
    project_dir: str | os.PathLike[str],
    python: str,
    node_ids: Iterable[str],
    timeout: float,
) -> frozenset[str] | None:
    """Collect the given node ids once, and return the ones pytest resolves.

    One throwaway `pytest --collect-only` run answers, for every id the
    coverage map can ever select, whether pytest can still resolve it. The
    ids the coverage pass recorded and the ids a fresh pytest process
    resolves can differ -- a parametrization baked from an object address, a
    timestamped parameter, a test renamed after the map was written -- and
    handing such an id to a mutant's run exits 4, reading SUSPICIOUS for a
    mutant that never got to run its resolvable tests.

    Args:
        project_dir: the project root, which is also pytest's working
            directory for the collection.
        python: interpreter to run the throwaway pytest under.
        node_ids: the candidate node ids, as the coverage map spells them.
        timeout: seconds before the collection is abandoned (returns None).

    Returns:
        the resolvable ids, or None when the collection itself failed for a
        reason that is not an unresolvable id -- a broken suite, a plugin
        error, an argument list too big for execve -- where filtering would
        hide a real problem the baseline check is responsible for catching.
    """
    ids = sorted(set(node_ids))
    if not ids:
        return frozenset()
    # The collected ids travel out of band: pytest's terminal output does not
    # list them at all under -q once the run ends in a usage error, and the
    # error's own text spells ids absolute and can drop a parametrized
    # suffix. The plugin records exactly what collection resolved to, even
    # when the run ends in that error (the hook sits in the finally block).
    fd, collected_path = tempfile.mkstemp(prefix="moonbuggy-collect-", suffix=".json")
    os.close(fd)
    env = dict(os.environ, MOONBUGGY_COLLECT_OUT=collected_path)
    resolved: set[str] = set()
    try:
        # The union can be too big for one execve (ARG_MAX bounds argv plus
        # the environment, ~1 MB on macOS), so the ids go out in chunks that
        # cannot. Each chunk is one throwaway collection; the answers union.
        for chunk in _argv_chunks(ids, ARGV_BUDGET):
            command = [
                python,
                "-m",
                "pytest",
                "--collect-only",
                "-q",
                "-p",
                "no:cacheprovider",
                "-p",
                "moonbuggy.collectrec",
                "--rootdir",
                str(project_dir),
                *chunk,
            ]
            try:
                proc = subprocess.run(
                    command,
                    cwd=str(project_dir),
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    env=env,
                )
            except subprocess.TimeoutExpired:
                return None
            except OSError:
                # E2BIG and friends: execve refused the process outright.
                # There is no partial answer to salvage, and inventing one
                # would mislabel resolvable ids; no filtering is the safe
                # fallback (the same one a broken suite gets).
                return None
            if proc.returncode not in (0, 4):
                # Exit 4 (usage error) is expected here -- it is the not-found
                # signal, and the recorded file still says what did collect.
                # Anything else means the suite itself is broken.
                return None
            try:
                with open(collected_path) as file:
                    payload = json.load(file)
                resolved |= frozenset(payload["ids"])
            except (OSError, ValueError, KeyError):
                return None
    finally:
        with contextlib.suppress(OSError):
            os.unlink(collected_path)
    return frozenset(resolved) & frozenset(ids)


def check_selection_is_runnable(
    project_dir: str | os.PathLike[str], selected: Collection[str]
) -> None:
    """Verify pytest can resolve the tests selection is about to ask for.

    Args:
        project_dir: the project root, which is also pytest's working
            directory for every run moonbuggy makes.
        selected: pytest node ids from the coverage map.

    Returns:
        None. The check either passes silently or raises.

    Raises:
        BaselineError: if any node id names a file that does not exist,
            which means the whole map is expressed in the wrong frame of
            reference and no result from it would mean anything.
    """
    project_dir = Path(project_dir)
    missing = sorted(
        node_id
        for node_id in selected
        if not (project_dir / node_id.split("::")[0]).exists()
    )
    if not missing:
        return None

    raise BaselineError(
        f"{len(missing)} of {len(selected)} selected tests cannot be found from "
        f"{project_dir}. The first is:\n  {missing[0]}\n"
        "This means pytest's rootdir is not the directory moonbuggy is running "
        "in, so the node ids in the coverage map are relative to somewhere "
        "else -- usually an enclosing project with its own pytest config. "
        "Running moonbuggy from that outer directory, or passing --project to "
        "point at it, resolves it. No mutation results were produced, because "
        "results from an unusable test selection would all be SUSPICIOUS and "
        "would read as a property of your code."
    )


def _warm_up_args(project_dir: str | os.PathLike[str], linemap: "LineMap") -> list[str]:
    """Args for the warm host's priming run: collect and import everything once."""
    return [*_base_args(project_dir), "-p", "no:cov", *sorted(linemap.all_tests())]


def _apply_in_place(mutant: Mutant) -> None:
    """Mutate an already-imported module inside a warm grandchild.

    Raises if the module was never imported or the swap cannot be made. The
    grandchild catches that deliberately, exits `COULD_NOT_APPLY`, and the
    parent reports UNAPPLIED for that one mutant and re-runs just it on the
    cold path -- no other mutant in the batch is affected. Loud failure is the
    point: a mutation that quietly does not apply is reported SURVIVED and
    looks exactly like a real finding.
    """
    from pathlib import Path

    from .codeswap import SwapFailed, apply_in_place, module_at

    if mutant.import_time_only:
        # Deliberately before any attempt to apply: for a plain function the
        # swap below would SUCCEED -- the live function object is right there
        # -- and the mutation would still change nothing, because the
        # import-time call that gives this line its effect already happened
        # before the host imported the suite. A silent no-op reads as a false
        # SURVIVED, so this refuses and the parent sends the mutant cold, to
        # the import hook that re-imports the module from mutated source and
        # re-runs the import (#129).
        raise SwapFailed(
            f"{mutant.module}:{mutant.line} only runs at import time: swapping "
            "__code__ cannot re-run the call that already happened"
        )

    target = str(Path(mutant.module).resolve())
    module = module_at(target)
    if module is None:
        raise SwapFailed(f"{mutant.module} was not imported by the warm host")
    apply_in_place(module, target, mutant.line, mutant.mutated)


def _apply_in_child(mutant: Mutant) -> None:
    """Install the mutation inside a forked child.

    The path is resolved relative to the child's cwd, which forkserver has
    already set to the project root.
    """
    install(str(Path(mutant.module).resolve()), mutant.line, mutant.mutated)


def _env_for(project_dir: str | os.PathLike[str], mutant: Mutant) -> dict[str, str]:
    project_dir = Path(project_dir)
    env = dict(os.environ)
    env[MUTANT_ENV_VAR] = json.dumps(
        {
            "path": str((project_dir / mutant.module).resolve()),
            "line": mutant.line,
            "mutated": mutant.mutated,
        }
    )
    return env
