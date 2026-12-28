"""Hardening follow-ups to the #123 fix (PR #141), two holes the review found.

1. The cold-fork fallback. When the warm host dies mid-batch, `_run_forked_batch`
   falls back to `forkserver.run_batch`, whose children run plain `pytest.main`
   with the raw `linemap.select_for` ids -- the one path PR #141 did not teach
   to drop unresolvable ids. A stale id there exits 4 and reads SUSPICIOUS,
   while the same mutant reads NO_COVERAGE on the serial path: a verdict that
   depends on whether the warm host happened to survive, against the invariant
   `_plan` itself documents ("a status emitted by only one of the two would be
   a verdict that depended on --jobs"). The fix threads the resolvable set
   through `_plan` so every path filters identically.

2. `_resolve_ids` argv ceiling. The throwaway `pytest --collect-only` gets the
   whole coverage-map id union as CLI arguments. execve's ARG_MAX is about
   1 MB on macOS including the environment, so a large-enough suite raises
   OSError E2BIG out of `subprocess.run` -- uncaught, it would crash
   `run_mutants` instead of degrading to "no filtering".
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from moonbuggy import forkserver, runner
from moonbuggy.coverage_pass import LineMap
from moonbuggy.mutant import Mutant

# Deliberately imported for its side effect, before the first fork below: the
# cold-fork children inherit pytest from the parent instead of importing it
# per child, the same thing runner.run_mutants does on the fork path.
forkserver.warm_up()

LIVE = "tests/test_mathx.py::test_sums_prices"
STALE = "tests/test_mathx.py::test_gone[0001-02-03T00:00:00]"


def _price_env(tmp_path: Path) -> tuple[Path, int]:
    """A one-test project whose one line mutates into a guaranteed error."""
    project = tmp_path / "proj"
    (project / "sample").mkdir(parents=True)
    (project / "tests").mkdir()
    (project / "sample" / "__init__.py").touch()
    (project / "conftest.py").touch()
    source = (
        "def price(books):\n"
        "    total = 0\n"
        "    for book in books:\n"
        "        total += book.price\n"
        "    return total\n"
    )
    (project / "sample" / "mathx.py").write_text(source)
    (project / "tests" / "test_mathx.py").write_text(
        "from collections import namedtuple\n\n"
        "from sample.mathx import price\n\n"
        "Book = namedtuple('Book', ['price'])\n\n\n"
        "def test_sums_prices():\n"
        "    assert price([Book(2), Book(3)]) == 5\n"
    )
    return project, source.splitlines().index("    return total") + 1


def _kill_mutant(line: int) -> Mutant:
    """The mutation the one test objects to: the price comes back wrong."""
    return Mutant(
        id=f"sample/mathx.py:{line}:probe:0",
        module="sample/mathx.py",
        line=line,
        operator="probe",
        original="    return total",
        mutated="return total + 1",
    )


def _map_with(project: Path, line: int, tests: set[str]) -> LineMap:
    """A coverage map attributing the mutated line to exactly `tests`."""
    key = (str((project / "sample" / "mathx.py").resolve()), line)
    return LineMap({key: set(tests)}, tests, project)


# --- 1a. _plan filters by the resolvable set -------------------------------


def test_plan_filters_unresolvable_ids_from_the_selection(tmp_path):
    """A mixed selection keeps only ids pytest can resolve; the rest run."""
    project, line = _price_env(tmp_path)
    mutant = _kill_mutant(line)
    linemap = _map_with(project, line, {LIVE, STALE})

    plan = runner._plan(project, [mutant], linemap, None, resolvable=frozenset({LIVE}))

    assert [(m.id, s) for _, m, s in plan["to_run"]] == [(mutant.id, [LIVE])]


def test_plan_all_unresolvable_reads_no_coverage(tmp_path):
    """A mutant whose every id is unresolvable is NO_COVERAGE, not a run.

    This is the consistency the invariant demands: the serial path settles
    exactly this mutant as NO_COVERAGE (the least-wrong answer, warning
    attached), so the batch path must settle it identically whether or not
    the warm host happened to survive.
    """
    project, line = _price_env(tmp_path)
    mutant = _kill_mutant(line)
    linemap = _map_with(project, line, {STALE})

    plan = runner._plan(project, [mutant], linemap, None, resolvable=frozenset({LIVE}))

    assert plan["to_run"] == []
    assert plan["results"][0].status == "NO_COVERAGE"
    assert plan["results"][0].tests_run == 0


def test_plan_without_a_resolvable_set_is_unchanged(tmp_path):
    """resolvable=None keeps today's behaviour: no filtering, raw selection."""
    project, line = _price_env(tmp_path)
    mutant = _kill_mutant(line)
    linemap = _map_with(project, line, {LIVE, STALE})

    plan = runner._plan(project, [mutant], linemap, None)

    assert [(m.id, s) for _, m, s in plan["to_run"]] == [
        (mutant.id, sorted({LIVE, STALE}))
    ]


def test_plan_filters_before_the_cache_key(tmp_path):
    """The cache key covers the selection, so a stale id must be out of it.

    Otherwise a run with the resolvable set and a replay without it (or the
    reverse) would read different cache entries for the same source state.
    """
    from moonbuggy.cache import ResultCache

    project, line = _price_env(tmp_path)
    mutant = _kill_mutant(line)
    linemap = _map_with(project, line, {LIVE, STALE})
    cache = ResultCache(tmp_path / "cache.json")

    plan = runner._plan(
        project,
        [mutant],
        linemap,
        cache,
        resolvable=frozenset({LIVE}),
    )

    # The key covers the selection, so naming STALE in it would make the
    # replay key differ from a serial-path run of the same mutant. Cheap
    # structural check: the serial path's key for the filtered selection
    # must be the same string.
    expected = cache.key_for(mutant, project, [LIVE])
    assert list(plan["keys"].values()) == [expected]


# --- 1b. the cold-fork fallback end to end ---------------------------------


@pytest.mark.slow
def test_cold_fork_fallback_drops_unresolvable_ids_and_still_verdicts(
    tmp_path, monkeypatch, capfd
):
    """Warm host dead, cold fallback running: a stale id must not cost the
    mutant its verdict.

    Before the fix the fallback handed the raw selection to plain
    `pytest.main`, which exits 4 on the stale id and read SUSPICIOUS
    (execution_crash) -- while the serial path read NO_COVERAGE for the same
    mutant, a verdict that depended on whether the warm host survived.
    """
    project, line = _price_env(tmp_path)
    mutant = _kill_mutant(line)
    linemap = _map_with(project, line, {LIVE, STALE})

    # The warm host dies before producing anything, exactly the shape that
    # sends _run_forked_batch down the cold path.
    monkeypatch.setattr(forkserver, "run_warm_batch", lambda *args, **kwargs: None)

    results = runner.run_mutants(
        project,
        [mutant],
        linemap,
        timeout=30,
        use_fork=True,
        jobs=1,
    )

    assert results[0].status == "KILLED", (
        f"expected the mutant's real verdict on the cold-fork fallback, "
        f"got {results[0].status}"
    )
    dropped = capfd.readouterr().err
    assert STALE in dropped, (
        f"the dropped id must be named in a warning, stderr was: {dropped!r}"
    )


# --- 2. _resolve_ids survives the argv ceiling ------------------------------


def test_resolve_ids_returns_none_on_e2big(tmp_path, monkeypatch):
    """execve refusing the argument list must degrade, not crash.

    A suite large enough to overflow ARG_MAX raised OSError E2BIG straight
    out of subprocess.run; only TimeoutExpired was caught. Returning None
    means "resolvability unknown" -- no filtering, the safe fallback the
    docstring already promises for a collection that failed.
    """
    from errno import E2BIG

    def explode(*args: object, **kwargs: object) -> object:
        raise OSError(E2BIG, "Argument list too long")

    monkeypatch.setattr(runner.subprocess, "run", explode)

    result = runner._resolve_ids(
        tmp_path, sys.executable, ["tests/test_a.py::test_one"], 10.0
    )

    assert result is None


def test_resolve_ids_batches_the_ids_under_the_argv_budget(tmp_path, monkeypatch):
    """An id union too big for one execve is split, and the answers union.

    Batching keeps filtering working for very large suites instead of giving
    up on it; every chunk's node-id argv must stay within the budget.
    """
    calls: list[list[str]] = []

    def fake_run(
        command: list[str],
        cwd: object = None,
        capture_output: object = None,
        text: object = None,
        timeout: object = None,
        env: dict[str, str] | None = None,
    ) -> SimpleNamespace:
        calls.append(command)
        assert env is not None
        with open(env["MOONBUGGY_COLLECT_OUT"], "w") as handle:
            asked = {arg for arg in command if arg.startswith("tests/")}
            json.dump({"ids": sorted({LIVE} & asked)}, handle)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    monkeypatch.setattr(runner, "ARGV_BUDGET", 60)

    ids = [
        LIVE,
        STALE,
        "tests/test_mathx.py::test_another_long_name_to_fill_the_chunk",
    ]
    result = runner._resolve_ids(tmp_path, sys.executable, ids, 10.0)

    assert result == frozenset({LIVE})
    assert len(calls) > 1, "three long ids must not fit one 60-byte chunk"
    for command in calls:
        asked = [arg for arg in command if arg.startswith("tests/")]
        argv_bytes = sum(len(arg.encode()) + 1 for arg in asked)
        # An id longer than the whole budget still gets attempted -- alone,
        # rather than dropped -- so only multi-id chunks must fit.
        assert argv_bytes <= runner.ARGV_BUDGET or len(asked) == 1


@pytest.mark.slow
def test_resolve_ids_returns_only_what_pytest_resolves(tmp_path):
    """The real subprocess answer: resolvable ids in, stale ids out."""
    project, _line = _price_env(tmp_path)

    result = runner._resolve_ids(project, sys.executable, {LIVE, STALE}, 60.0)

    assert result == frozenset({LIVE})


# --- the dropped-id warning is a print, not a warnings.warn -----------------


def test_dropped_id_warning_cannot_become_a_collection_crash():
    """A project with filterwarnings = ["error"] must not turn the drop
    notice into the very usage error being handled: the warning travels on
    stderr as text, never through the warnings machinery."""
    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stderr(buffer):
        forkserver.warn_dropped_ids([STALE])

    text = buffer.getvalue()
    assert STALE in text
    assert "moonbuggy: warning:" in text


# --- the run_one signature stays the serial path's single source -------------


def test_run_one_filters_with_the_resolvable_set(tmp_path):
    """Pins the serial-path filter PR #141 added, so a refactor of _plan
    cannot silently desync the two copies of the selection logic."""
    project, line = _price_env(tmp_path)
    mutant = _kill_mutant(line)
    linemap = _map_with(project, line, {LIVE, STALE})

    result = runner.run_one(
        project,
        mutant,
        linemap,
        timeout=30,
        python=sys.executable,
        resolvable=frozenset({LIVE}),
    )

    assert result.status == "KILLED"
