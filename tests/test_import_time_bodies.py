"""Import-time-only function bodies are measured, not reported NO_COVERAGE.

A class decorator's helper runs when the module imports -- before any test
context starts -- so the coverage pass sees it execute with no test at all,
and selection used to read that as "genuinely uncovered": every mutant in the
body reported NO_COVERAGE (#129) even though tests assert on what it installed.

The fix has three moving parts, each tested here: the coverage pass records
which lines executed only with the empty (pre-test) context; selection widens
those to the whole suite exactly as module-level lines always were; and the
warm path refuses to apply such a mutant in place -- the `__code__` swap
cannot re-run a call that already happened -- sending it to the cold forks,
where the import hook re-imports the module from mutated source and produces
a real verdict.
"""

import json
import subprocess
import sys
from dataclasses import replace
from typing import cast

import pytest

from moonbuggy import forkserver
from moonbuggy.codeswap import SwapFailed
from moonbuggy.coverage_pass import LineMap, LineMapDict
from moonbuggy.forkserver import Job
from moonbuggy.mutant import Mutant
from moonbuggy.runner import _apply_in_place, _plan, _rerun_cold

TEST = Mutant(
    id="calc.py:3:constant_int:0",
    module="calc.py",
    line=3,
    operator="constant_int",
    original="return 0",
    mutated="return 1",
)

OTHER = replace(TEST, line=9, id="calc.py:9:constant_int:0")


def map_with_import_time(project_dir, import_time):
    """A map whose test set is two tests, with the given import-time lines.

    Both the covering map and the import-time evidence are keyed the way the
    real map keys them: on the resolved absolute path of the module.
    """
    module = str(project_dir / "calc.py")
    return LineMap(
        {(module, 9): {"tests/test_a.py::test_one"}},
        ["tests/test_a.py::test_one", "tests/test_b.py::test_two"],
        project_dir,
        [(module, line) for line in import_time],
    )


UNEXECUTED = replace(TEST, line=20, id="calc.py:20:constant_int:0")


def test_an_import_time_body_widens_to_the_whole_suite(tmp_path):
    linemap = map_with_import_time(tmp_path, [3])

    selected = linemap.select_for(TEST)

    assert selected == {
        "tests/test_a.py::test_one",
        "tests/test_b.py::test_two",
    }


def test_covering_tests_win_over_the_widening(tmp_path):
    # A body called at import AND by a test is attributed to that test; the
    # precise set is strictly better than the whole suite, so it wins.
    linemap = map_with_import_time(tmp_path, [9])

    assert linemap.select_for(OTHER) == {"tests/test_a.py::test_one"}


def test_a_genuinely_uncovered_line_stays_empty(tmp_path):
    # Never executed at all: no widening. NO_COVERAGE still means dead code,
    # which is the finding the status exists to report.
    linemap = map_with_import_time(tmp_path, [3])

    assert linemap.select_for(UNEXECUTED) == set()


def test_the_reason_names_all_three_kinds_of_selection(tmp_path):
    linemap = map_with_import_time(tmp_path, [3])

    assert linemap.selection_reason(TEST) == "import_time"
    assert linemap.selection_reason(replace(TEST, module_level=True)) == "module_level"
    assert linemap.selection_reason(OTHER) == "coverage"


def test_relative_import_time_entries_resolve_like_the_map_does(tmp_path):
    # The serialised form may hold project-relative paths, exactly as the
    # `lines` entries may; a relative entry must widen the same way.
    linemap = LineMap(
        {},
        ["tests/test_a.py::test_one"],
        tmp_path,
        [("calc.py", 3)],
    )

    assert linemap.select_for(TEST) == {"tests/test_a.py::test_one"}


def test_the_serialised_map_round_trips_the_evidence(tmp_path):
    linemap = map_with_import_time(tmp_path, [3])

    restored = LineMap.from_dict(linemap.to_dict(), tmp_path)

    assert restored.selection_reason(TEST) == "import_time"


def test_a_map_serialised_before_the_evidence_existed_still_loads(tmp_path):
    old = cast(
        LineMapDict,
        {
            "tests": ["tests/test_a.py::test_one"],
            "lines": [],
        },
    )

    restored = LineMap.from_dict(old, tmp_path)

    assert restored.selection_reason(TEST) == "coverage"


def test_the_plan_flags_the_mutant_and_widens_its_selection(tmp_path):
    linemap = map_with_import_time(tmp_path, [3])

    plan = _plan(tmp_path, [TEST], linemap, None)

    assert plan["results"] == {}
    ((index, mutant, selected),) = plan["to_run"]
    assert index == 0
    assert mutant.import_time_only
    assert sorted(selected) == [
        "tests/test_a.py::test_one",
        "tests/test_b.py::test_two",
    ]


def test_an_unflagged_mutant_is_not_flagged(tmp_path):
    linemap = map_with_import_time(tmp_path, [9])

    plan = _plan(tmp_path, [OTHER], linemap, None)

    ((_, mutant, _),) = plan["to_run"]
    assert not mutant.import_time_only


def test_the_warm_path_refuses_an_import_time_mutant_outright(tmp_path):
    # It must refuse BEFORE attempting the swap: for a plain function the
    # swap would succeed and the mutation would silently do nothing, which
    # is exactly the false SURVIVED this flag exists to prevent.
    flagged = replace(TEST, import_time_only=True)

    with pytest.raises(SwapFailed, match="only runs at import time"):
        _apply_in_place(flagged)


def test_a_non_flagged_mutant_is_not_refused_early(tmp_path):
    # Without the flag the normal reasons apply (here: module never
    # imported), so the refusal must be keyed on the flag alone.
    with pytest.raises(SwapFailed, match="was not imported"):
        _apply_in_place(TEST)


def test_cold_rerun_replaces_only_the_unapplied(tmp_path, monkeypatch):
    def fake_run_batch(
        project_dir, jobs, timeout, apply, concurrency, extra_args=(), **kwargs
    ):
        # `child_output_tail` arrived with #137's captured-stderr plumbing;
        # the rerun's tails contract is asserted separately.
        kwargs.pop("child_output_tail", None)
        assert not kwargs, f"unexpected keyword arguments: {sorted(kwargs)}"
        assert len(jobs) == 1, "only the UNAPPLIED job is re-run"
        return ["KILLED"]

    monkeypatch.setattr(forkserver, "warm_up", lambda: None)
    monkeypatch.setattr(forkserver, "run_batch", fake_run_batch)

    statuses = _rerun_cold(
        tmp_path, [Job(TEST, [])], ["UNAPPLIED", "SURVIVED"], timeout=30.0
    )

    assert statuses == ["KILLED", "SURVIVED"]


def test_cold_rerun_is_a_no_op_without_unapplied(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("nothing to re-run, so nothing may fork")

    monkeypatch.setattr(forkserver, "warm_up", fail)
    monkeypatch.setattr(forkserver, "run_batch", fail)

    statuses = _rerun_cold(tmp_path, [Job(TEST, [])], ["KILLED"], timeout=30.0)

    assert statuses == ["KILLED"]


# --- end to end -------------------------------------------------------------
# Real runs, one pytest process per mutant: everything below this line pays
# the subprocess price, so it is gated behind `slow` like every e2e here.

DECORATOR_PROJECT = """\
\"\"\"A registry filled in by a class decorator at import time.\"\"\"

REGISTRY = {}


def register(name):
    \"\"\"Install the decorated class in the registry under `name`.\"\"\"

    def install(cls):
        REGISTRY[name] = cls
        cls.registered_name = name
        return cls

    return install


@register("widget")
class Widget:
    pass
"""

DECORATOR_TESTS = """\
from registry import REGISTRY, Widget


def test_widget_is_registered():
    assert REGISTRY["widget"] is Widget
    assert Widget.registered_name == "widget"
"""


@pytest.fixture
def decorator_project(tmp_path):
    (tmp_path / "registry.py").write_text(DECORATOR_PROJECT)
    (tmp_path / "test_registry.py").write_text(DECORATOR_TESTS)
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "conftest.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).parent))\n"
    )
    return tmp_path


def _moonbuggy(project, *args, expect=None):
    proc = subprocess.run(
        [sys.executable, "-m", "moonbuggy.cli", "--operators", "all", *args],
        cwd=project,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if expect is not None:
        assert proc.returncode == expect, (
            f"{proc.returncode}\n{proc.stdout}\n{proc.stderr}"
        )
    return proc


def _records(project):
    lines = (project / ".moonbuggy" / "results.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines if line]


@pytest.mark.slow
def test_a_decorator_body_gets_a_real_verdict(decorator_project):
    _moonbuggy(decorator_project)
    records = {r["original"]: r for r in _records(decorator_project)}

    assert records, "the run produced no records at all"
    # The acceptance criterion: nothing in a decorator the tests exercise
    # reads as NO_COVERAGE any more.
    assert not [r for r in records.values() if r["status"] == "NO_COVERAGE"]
    # And the verdict is real, not just relabelled: deleting the registry
    # install must be noticed by the test that asserts on it. Deleting
    # `REGISTRY[name] = cls` leaves the lookup with a KeyError rather than a
    # failed assert, so the kill arrives as KILLED_BY_ERROR -- a kill either
    # way, which is what distinguishes this from the old NO_COVERAGE.
    assert records["REGISTRY[name] = cls"]["status"] in ("KILLED", "KILLED_BY_ERROR")
    assert records["cls.registered_name = name"]["status"] in (
        "KILLED",
        "KILLED_BY_ERROR",
    )


@pytest.mark.slow
def test_the_coverage_pass_records_import_time_executions(decorator_project):
    from moonbuggy.coverage_pass import run_coverage_pass

    linemap = run_coverage_pass(decorator_project, decorator_project / ".")
    install_line = DECORATOR_PROJECT.splitlines().index("        REGISTRY[name] = cls")
    body = linemap.tests_covering("registry.py", install_line + 1)

    assert body == set(), "the install body ran inside a test context?"
    mutant = Mutant(
        id=f"registry.py:{install_line + 1}:statement_deletion:0",
        module="registry.py",
        line=install_line + 1,
        operator="statement_deletion",
        original="REGISTRY[name] = cls",
        mutated="pass",
    )
    assert linemap.selection_reason(mutant) == "import_time"
    assert len(linemap.select_for(mutant)) == len(linemap.all_tests())
