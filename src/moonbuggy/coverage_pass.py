"""The coverage pass: one instrumented run producing a line -> covering-tests map.

This is the input to coverage-guided test selection, the largest single speed
lever in the design. The mechanism is pytest-cov's per-test contexts:
the fastest of the candidates measured, and the only one recording real pytest
node ids -- and node ids are what selection has to hand
back to pytest.

Correctness here is asymmetric. A map missing a covering test makes moonbuggy
run too few tests and report a false SURVIVED, which looks exactly like a real
finding. A map with a spurious extra test only costs time. Every judgement call
below therefore favours the larger set.
"""

import os
import subprocess
import sys
import tempfile
from collections.abc import Collection, Iterable
from pathlib import Path
from typing import NotRequired, TypedDict

from . import baseline, forkserver
from .mutant import Mutant


class LineEntry(TypedDict):
    """One source line's coverage, as :meth:`LineMap.to_dict` serialises it."""

    file: str
    line: int
    tests: list[str]


class ImportTimeEntry(TypedDict):
    """One line the coverage pass saw executed only before any test began.

    Same shape as a :class:`LineEntry` minus the tests, which is the point:
    there are none. Serialised by :meth:`LineMap.to_dict` so the evidence
    survives the line-map cache.
    """

    file: str
    line: int


class LineMapDict(TypedDict):
    """The whole map as plain data. See :meth:`LineMap.to_dict`."""

    tests: list[str]
    lines: list[LineEntry]
    import_time: NotRequired[list[ImportTimeEntry]]


class LineMap:
    """Which tests execute which lines."""

    def __init__(
        self,
        mapping: dict[tuple[str, int], set[str]],
        tests: Iterable[str],
        project_dir: str | os.PathLike[str],
        import_time: Collection[tuple[str, int]] = (),
    ) -> None:
        self._mapping = mapping
        self._tests = set(tests)
        self._project_dir = Path(project_dir)
        # `_normalise` resolves a module path per `select_for`, and `_plan`
        # calls it once per mutant: 560 mutants over 40 distinct modules is
        # 560 resolves where 40 would do, at ~18us each. The project root is
        # fixed for this map's whole life, so the answer cannot change.
        self._resolved: dict[str, str] = {}
        # Lines the coverage pass saw execute only before any test context
        # started -- a class decorator's helper running at import, say. See
        # `select_for` for why they widen. Entries are normalised here rather
        # than trusted: `read_coverage_data` passes resolved paths but
        # `from_dict` passes whatever the cache file held.
        self._import_time = {(self._normalise(f), n) for f, n in import_time}

    def tests_covering(self, module: str, line: int) -> set[str]:
        """The node ids of tests that executed `line` of `module`."""
        return self._mapping.get((self._normalise(module), line), set())

    def all_tests(self) -> set[str]:
        """Every test node id the instrumented run observed."""
        return set(self._tests)

    def select_for(self, mutant: Mutant) -> set[str]:
        """The tests to run for one mutant.

        Mutants whose line the map cannot attribute to any test get the whole
        suite, in either of two ways. A module-level line runs at import time,
        outside every test body. An import-time-only function body -- a helper
        a class decorator calls, say -- runs just as early, but statically it
        looks deferred, and the coverage pass saw it execute only with no test
        context at all. Either way, "no covering tests" is indistinguishable
        from "genuinely uncovered", and running everything is the wasteful
        side of the trade this map always takes: a spurious extra test costs
        time, a missing one is a false finding.
        """
        if mutant.module_level:
            return self.all_tests()
        covering = self.tests_covering(mutant.module, mutant.line)
        if covering or not self._executed_at_import(mutant):
            return covering
        return self.all_tests()

    def selection_reason(self, mutant: Mutant) -> str:
        """Why :meth:`select_for` chose what it chose, as one token.

        The same three answers `moonbuggy verify` reports: ``module_level``
        for an import-time line outside any function body, ``import_time``
        for a function body the coverage pass saw execute only at import
        time, and ``coverage`` for everything else -- including an empty
        set, which is then a genuine no-coverage rather than an artefact.

        Args:
            mutant: the mutant whose selection is being explained. Suppression
                is not decided here: callers settle ``suppressed`` first,
                because it wins before selection runs at all.

        Returns:
            One of ``module_level``, ``import_time`` or ``coverage``.
        """
        if mutant.module_level:
            return "module_level"
        if self._executed_at_import(mutant) and not self.tests_covering(
            mutant.module, mutant.line
        ):
            return "import_time"
        return "coverage"

    def _executed_at_import(self, mutant: Mutant) -> bool:
        """Whether the mutant's line ran only before any test context began."""
        return (self._normalise(mutant.module), mutant.line) in self._import_time

    def _normalise(self, module: str) -> str:
        cached = self._resolved.get(module)
        if cached is not None:
            return cached
        path = Path(module)
        if not path.is_absolute():
            path = self._project_dir / path
        resolved = str(path.resolve())
        self._resolved[module] = resolved
        return resolved

    def to_dict(self) -> LineMapDict:
        """The whole map as plain data, for serialising or inspecting."""
        result: LineMapDict = {
            "tests": sorted(self._tests),
            "lines": [
                {"file": path, "line": line, "tests": sorted(tests)}
                for (path, line), tests in sorted(self._mapping.items())
            ],
        }
        if self._import_time:
            # Omitted when empty, so a map without import-time evidence
            # serialises exactly as it did before the field existed.
            result["import_time"] = [
                {"file": path, "line": line}
                for (path, line) in sorted(self._import_time)
            ]
        return result

    @classmethod
    def from_dict(
        cls, data: LineMapDict, project_dir: str | os.PathLike[str]
    ) -> "LineMap":
        """The map :meth:`to_dict` serialised, against the same project root.

        File entries are re-resolved against `project_dir`: the in-memory
        map keys on resolved absolute paths (that is what ``_normalise``
        produces for lookups), while the serialised form may hold
        project-relative entries -- the line-map cache stores them that way
        so the file survives the project moving. ``read_coverage_data``
        resolves the same way when building a map from live data.

        Args:
            data: plain data in :meth:`to_dict`'s exact shape.
            project_dir: the project root the original map was built against.

        Returns:
            A :class:`LineMap` equivalent to the one that produced `data`.

        Raises:
            KeyError: if `data` is not in :meth:`to_dict`'s shape. Callers
                read it from this module's own cache file, so a shape
                mismatch is corruption the loader already screens for; the
                exception is allowed to propagate rather than guessed away.
        """
        root = Path(project_dir).resolve()
        mapping: dict[tuple[str, int], set[str]] = {
            (
                entry["file"]
                if Path(entry["file"]).is_absolute()
                else str(root / entry["file"]),
                entry["line"],
            ): set(entry["tests"])
            for entry in data["lines"]
        }
        # Absent rather than empty in maps serialised before import-time
        # evidence existed; the line-map cache's version bump makes a payload
        # without the field stale anyway, but from_dict reads what it is given.
        import_time: list[ImportTimeEntry] = data.get("import_time", [])
        entries = [
            (
                entry["file"]
                if Path(entry["file"]).is_absolute()
                else str(root / entry["file"]),
                entry["line"],
            )
            for entry in import_time
        ]
        return cls(mapping, data["tests"], project_dir, entries)

    def augment_with(self, known_tests: Iterable[str]) -> "LineMap":
        """A copy of this map with `known_tests` unioned into the test set.

        Same union rule ``read_coverage_data`` applies to the recorder's
        outcomes: tests that exist but covered nothing measured still belong
        in ``all_tests()``, because module-level mutants widen to the whole
        suite and an empty set would report them NO_COVERAGE -- a claim
        about the user's suite that is really about ours.

        Args:
            known_tests: node ids one fresh run of the suite executed.

        Returns:
            A new :class:`LineMap`; the original is untouched, so a caller
                that falls back to a fresh coverage pass is not polluted.
        """
        return LineMap(
            self._mapping,
            self._tests
            | {
                t for t in known_tests if "::" in t and not t.endswith("::<collection>")
            },
            self._project_dir,
            self._import_time,
        )


def coverage_core_env() -> dict[str, str]:
    """Environment overrides for one instrumented child process.

    On Python 3.14 coverage defaults to its ``sysmon`` core, which, under
    pytest-cov's per-test contexts, records a line only for the first test
    that runs it. Every other covering test is then missing from the map, so
    mutants on that line run too few tests and report a false SURVIVED. The
    ``ctrace`` core, the default before 3.14, records them all.

    The result is for a forked or spawned child's environment only; nothing
    here writes ``os.environ``. It is empty when the caller already chose a
    core with ``COVERAGE_CORE`` (their choice stands) and on versions whose
    default core is unaffected.

    Returns:
        Variables to add to the environment of one instrumented child.
    """
    if sys.version_info < (3, 14) or os.environ.get("COVERAGE_CORE"):
        return {}
    return {"COVERAGE_CORE": "ctrace"}


def run_coverage_pass(
    project_dir: str | os.PathLike[str],
    source_dir: str | os.PathLike[str],
    python: str | None = None,
    extra_args: Iterable[str] = (),
    use_fork: bool | None = None,
    timeout: int = 600,
) -> LineMap:
    """Run the suite once under coverage, returning a LineMap."""
    project_dir = Path(project_dir)
    python = python or sys.executable

    args = [
        "-q",
        "-p",
        "no:cacheprovider",
        "--rootdir",
        str(project_dir),
        f"--cov={source_dir}",
        "--cov-context=test",
        "--cov-report=",
        *extra_args,
    ]

    with tempfile.TemporaryDirectory() as tmp:
        data_file = Path(tmp) / "coverage-data"

        if use_fork is None:
            use_fork = forkserver.available()

        if use_fork:
            # Forking skips a full interpreter startup. Measured at a third of
            # total run time before this change.
            code = forkserver.run_pytest_in_fork(
                project_dir,
                args,
                {"COVERAGE_FILE": str(data_file), **coverage_core_env()},
                timeout,
            )
            if code is None:
                raise CoveragePassError(-1, "coverage pass timed out", "")
            stdout = stderr = ""
        else:
            proc = subprocess.run(
                [python, "-m", "pytest", *args],
                cwd=project_dir,
                capture_output=True,
                text=True,
                env=_env_with_data_file(data_file),
            )
            code, stdout, stderr = proc.returncode, proc.stdout, proc.stderr

        # Exit code 1 means tests failed, which is fine here: the map is still
        # valid, and a suite that is already red is the user's problem to see
        # reported rather than a reason to refuse to run.
        if code not in (0, 1):
            raise CoveragePassError(code, stdout, stderr)
        return read_coverage_data(data_file, project_dir)


def run_baseline_pass(
    project_dir: str | os.PathLike[str],
    source_dir: str | os.PathLike[str],
    probes: int = 1,
    python: str | None = None,
    timeout: int = 600,
    extra_args: Iterable[str] = (),
) -> tuple[LineMap, set[str]]:
    """Coverage pass plus flakiness probe, for the paths that cannot fork.

    Same evidence as the warm session gathers (see
    :func:`moonbuggy.forkserver.run_warm_session`), collected the slow way: the
    suite runs ``1 + probes`` times as separate processes, each writing its
    per-test outcomes to a file the parent reads back.

    Args:
        project_dir: project root.
        source_dir: directory to measure coverage of.
        probes: extra unmutated runs used to detect flaky tests.
        python: interpreter to run pytest with when forking is unavailable.
        timeout: seconds before one suite run is abandoned.
        extra_args: pytest arguments to add to every run.

    Returns:
        ``(linemap, flaky_test_ids)``.

    Raises:
        BaselineError: if no tests ran or the suite is already failing.
        CoveragePassError: if pytest could not complete at all.
    """
    project_dir = Path(project_dir)
    python = python or sys.executable

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        data_file = tmp_dir / "coverage-data"
        runs: list[dict[str, str]] = []

        for index in range(1 + probes):
            outcomes_file = tmp_dir / f"outcomes-{index}.json"
            args = [
                "-q",
                "-p",
                "no:cacheprovider",
                "--rootdir",
                str(project_dir),
                "-p",
                "moonbuggy.baseline",
            ]
            if index == 0:
                args += [f"--cov={source_dir}", "--cov-context=test", "--cov-report="]
            else:
                # Probe runs need no instrumentation: they exist to observe
                # outcomes, and coverage would only slow them down.
                args += ["-p", "no:cov"]
            args += list(extra_args)

            env = {"COVERAGE_FILE": str(data_file), **baseline.probe_env(outcomes_file)}
            if index == 0:
                env.update(coverage_core_env())
            code = _run_pytest(project_dir, args, env, python, timeout)
            if code not in (0, 1, 5):
                raise CoveragePassError(code, "", "")
            runs.append(baseline.read_outcomes(outcomes_file))

        flaky = baseline.check(runs)
        linemap = read_coverage_data(data_file, project_dir, known_tests=runs[0])
        return linemap, flaky


def _run_pytest(
    project_dir: str | os.PathLike[str],
    args: list[str],
    env: dict[str, str],
    python: str,
    timeout: int,
) -> int:
    if forkserver.available():
        code = forkserver.run_pytest_in_fork(project_dir, args, env, timeout)
        if code is None:
            raise CoveragePassError(-1, "coverage pass timed out", "")
        return code

    full_env = dict(os.environ)
    full_env.update(env)
    proc = subprocess.run(
        [python, "-m", "pytest", *args],
        cwd=project_dir,
        capture_output=True,
        text=True,
        env=full_env,
    )
    return proc.returncode


class CoveragePassError(RuntimeError):
    """pytest could not complete the instrumented run at all."""

    def __init__(self, returncode: int, stdout: str, stderr: str) -> None:
        super().__init__(
            f"coverage pass failed (pytest exit {returncode}).\n{stdout}\n{stderr}"
        )
        self.returncode = returncode


def _env_with_data_file(data_file: str | os.PathLike[str]) -> dict[str, str]:
    env = dict(os.environ)
    env["COVERAGE_FILE"] = str(data_file)
    env.update(coverage_core_env())
    return env


def prewarm_reader() -> None:
    """Import `coverage` in the parent, before the warm host is forked.

    The warm-session path imports coverage twice, one after the other, and
    both are on the critical path. The host imports it when pytest-cov starts
    the instrumented run; the parent imports it again in
    :func:`read_coverage_data`, once the host has finished and handed back its
    evidence. That is ~36ms of identical work, done serially, twice.

    Doing it here collapses the two into one. The host inherits the import
    across the fork, and the parent's own read then needs nothing. Note the
    direction is a parent import *added*: it is work the parent was going to do
    anyway, just done earlier, and the host still imports coverage itself when
    pytest-cov starts.

    Importing coverage starts no measurement and creates no `Coverage`
    object, so the host still builds its own from scratch. And coverage is not
    the project under mutation, so the rule the parent actually has to obey --
    never import the code being mutated -- is untouched.
    """
    import coverage

    _ = coverage


def read_coverage_data(
    data_file: str | os.PathLike[str],
    project_dir: str | os.PathLike[str],
    known_tests: Iterable[str] = (),
) -> LineMap:
    """Build a LineMap from a coverage data file.

    Args:
        data_file: path to the coverage database the instrumented run wrote.
        project_dir: the project root, used to resolve module paths.
        known_tests: every test node id the run actually executed, from the
            outcome recorder. Coverage contexts only name tests that executed
            a *measured* line, so a module whose functions are never called
            during any test contributes no contexts at all -- and then
            `all_tests()` is empty, and a module-level mutant that widens to
            "the whole suite" runs nothing and is reported NO_COVERAGE -- a
            claim about the user's suite that is really about ours. Found
            during a search of real-world open-source suites for module-level
            mis-attributions; see tests/test_module_level_aliases.py.

    Returns:
        A :class:`LineMap` of which tests executed which lines.
    """
    import coverage

    data = coverage.CoverageData(basename=str(data_file))
    data.read()

    mapping: dict[tuple[str, int], set[str]] = {}
    tests: set[str] = set()
    import_time: set[tuple[str, int]] = set()
    for filename in data.measured_files():
        resolved = str(Path(filename).resolve())
        for line, contexts in data.contexts_by_lineno(filename).items():
            # Contexts are `<nodeid>|<phase>`. The phase suffix has to go: the
            # id is handed back to pytest to select with. Phases are unioned
            # rather than filtered to `run`, so a line executed in a fixture is
            # credited to the tests that use that fixture.
            covering = {c.split("|")[0] for c in contexts if c and "::" in c}
            if covering:
                mapping.setdefault((resolved, line), set()).update(covering)
                tests.update(covering)
            else:
                # Executed, but with no test context at all -- pytest-cov runs
                # with the empty context until the first test starts, so this
                # is an import-time execution: a class decorator's helper, a
                # module statement, a collection-time call. Recorded as its
                # own fact rather than dropped: "no test executed this line"
                # is false for these, and the difference is what keeps a
                # decorator body from reading as dead code (#129). Class-body
                # and module statements land here too; `module_level` already
                # widens those, so the extra evidence is redundant, not wrong.
                import_time.add((resolved, line))

    # Union rather than replacement: the recorder knows which tests ran, the
    # contexts know which touched the source. Selection's stated bias is
    # toward the larger set, because a missing covering test is a false finding
    # (a SURVIVED, or a NO_COVERAGE when the set empties) and a spurious one
    # only costs time.
    tests.update(
        t for t in known_tests if "::" in t and not t.endswith("::<collection>")
    )
    return LineMap(mapping, tests, project_dir, import_time)
