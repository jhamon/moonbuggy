"""Issue #126: a forked child's stderr travels with the verdicts that need it.

Before capture, every forked child pointed fd 2 at /dev/null, so a crashed or
hung mutant was undiagnosable after the fact. Now the parent holds a bounded
last-N pipe buffer per child, and the tail is attached to Result -- and to the
JSONL record -- on exactly the statuses where a reader would act on it:
SUSPICIOUS, TIMEOUT and KILLED_BY_ERROR. Nothing here may change a status:
every test in this file pins a status that was decided identically before
capture existed, alongside the evidence that now travels with it.
"""

import json
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from moonbuggy import forkserver
from moonbuggy.cache import ResultCache
from moonbuggy.coverage_pass import run_coverage_pass
from moonbuggy.forkserver import _TAIL_LIMIT, _ChildTap, _ChildTaps
from moonbuggy.inmemory import install
from moonbuggy.killreason import TEST_ERRORED
from moonbuggy.mutant import Mutant
from moonbuggy.report import RECORD_SCHEMA, read_jsonl, record_for, render_line
from moonbuggy.runner import Result, run_mutants, run_one, run_session

# Deliberately imported for its side effect, before the first fork below: the
# cold-fork children inherit pytest from the parent instead of importing it
# per child, the same thing runner.run_mutants does on the fork path.
forkserver.warm_up()

pytestmark = pytest.mark.slow


def _price_env(tmp_path: Path) -> tuple[Path, int]:
    """A one-test project whose one line mutates into a guaranteed error.

    Returns:
        (project root, 1-based line number of the ``return total`` line).
    """
    project = tmp_path / "proj"
    (project / "sample").mkdir(parents=True)
    (project / "tests").mkdir()
    (project / "sample" / "__init__.py").touch()
    (project / "conftest.py").touch()
    source = (
        "import sys\n"
        "\n"
        "\n"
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


def _error_mutant(line: int) -> Mutant:
    """The mutation that makes the selected test raise rather than object.

    Deliberately announces itself on stderr before dying: pytest reports
    failures on stdout, so the stderr tail's diagnosable content for a
    KILLED_BY_ERROR is whatever the child itself wrote to stderr -- exactly
    the evidence #126 exists to keep.
    """
    return Mutant(
        id=f"sample/mathx.py:{line}:probe:0",
        module="sample/mathx.py",
        line=line,
        operator="probe",
        original="    return total",
        # Unindented: `replace_line` restores the target line's indentation,
        # and a pre-indented `mutated` would be double-indented -- a fixture
        # bug that misapplied the mutation rather than a capture bug.
        mutated="sys.stderr.write('mutant speaks, then dies'); return total / 0",
    )


def _survivor_mutant(line: int) -> Mutant:
    """The mutation no test notices: the suite still passes with it in."""
    return Mutant(
        id=f"sample/mathx.py:{line}:probe:0",
        module="sample/mathx.py",
        line=line,
        operator="probe",
        original="    return total",
        mutated="return total + 0",
    )


def _hang_mutant(line: int) -> Mutant:
    """The mutation that hangs the selected test after writing to stderr.

    Note where the diagnosable evidence comes from: pytest's own capture
    folds the in-test stderr write into its report, and the child hangs
    before pytest ever writes that report -- so ``spin entered`` is NOT in
    the tail. What IS in the tail is the pytest-faulthandler stack dump the
    parent's faulthandler timeout triggers: the hang's own location, which
    is exactly what a reader of a TIMEOUT record needs.
    """
    return Mutant(
        id=f"sample/spinner.py:{line}:probe:0",
        module="sample/spinner.py",
        line=line,
        operator="probe",
        original="    return seconds",
        mutated="time.sleep(30)",
    )


def _apply_from(project: Path) -> Callable[[Mutant], None]:
    """The install callback `run_in_fork` needs, bound to this project."""

    def apply(mutant: Mutant) -> None:
        install(str((project / mutant.module).resolve()), mutant.line, mutant.mutated)

    return apply


def _spin_env(tmp_path: Path) -> tuple[Path, int]:
    """A project whose mutation hangs only after announcing itself on stderr.

    Returns:
        (project root, 1-based line number of the ``return seconds`` line).
    """
    project = tmp_path / "hangproj"
    (project / "sample").mkdir(parents=True)
    (project / "tests").mkdir()
    (project / "sample" / "__init__.py").touch()
    (project / "conftest.py").touch()
    source = (
        "def spin(seconds):\n"
        "    import sys\n"
        "    import time\n"
        "    print('spin entered', file=sys.stderr)\n"
        "    return seconds\n"
    )
    (project / "sample" / "spinner.py").write_text(source)
    (project / "tests" / "test_spinner.py").write_text(
        "from sample.spinner import spin\n\n\n"
        "def test_spin_returns_zero_for_zero():\n"
        "    assert spin(0) == 0\n"
    )
    return project, source.splitlines().index("    return seconds") + 1


def _chunks(text: str, size: int) -> Iterator[str]:
    for start in range(0, len(text), size):
        yield text[start : start + size]


def test_tap_keeps_only_the_last_n_bytes():
    tail_text = "".join(f"line {index}\n" for index in range(3000))
    tap = _ChildTap()
    write_fd = tap.open()
    for chunk in _chunks(tail_text, 4096):
        os.write(write_fd, chunk.encode("utf-8"))
        tap.drain()  # what the reap loop does every tick
    os.close(write_fd)
    tap.drain()
    tail = tap.take()
    assert tail == tail_text[-_TAIL_LIMIT:].strip()


def test_tap_reports_none_for_a_quiet_child():
    tap = _ChildTap()
    write_fd = tap.open()
    os.close(write_fd)
    tap.drain()
    assert tap.take() is None


def test_tap_survives_drain_after_take():
    tap = _ChildTap()
    write_fd = tap.open()
    os.write(write_fd, b"evidence\n")
    tap.drain()
    os.close(write_fd)
    assert tap.take() == "evidence"
    assert tap.take() is None  # spent, not raising: capture never fails a run


def test_taps_combine_labelled_streams():
    taps = _ChildTaps()
    out_write, err_write = taps.open()
    os.write(out_write, b"from stdout\n")
    os.write(err_write, b"from stderr\n")
    os.close(out_write)
    os.close(err_write)
    taps.drain()
    tail = taps.take()
    assert tail == "[stderr]\nfrom stderr\n[stdout]\nfrom stdout"
    assert taps.take() is None


def test_cold_fork_error_kill_carries_stderr(tmp_path):
    project, line = _price_env(tmp_path)
    tail_box: list[str | None] = [None]
    status = forkserver.run_in_fork(
        project,
        _error_mutant(line),
        ["tests/test_mathx.py::test_sums_prices"],
        timeout=10,
        install_mutation=_apply_from(project),
        child_output_tail=tail_box,
    )
    assert status == "KILLED_BY_ERROR"
    assert tail_box[0] is not None
    assert "mutant speaks, then dies" in tail_box[0]


def test_cold_fork_survivor_carries_no_stderr(tmp_path):
    project, line = _price_env(tmp_path)
    tail_box: list[str | None] = ["sentinel"]
    status = forkserver.run_in_fork(
        project,
        _survivor_mutant(line),
        ["tests/test_mathx.py::test_sums_prices"],
        timeout=10,
        install_mutation=_apply_from(project),
        child_output_tail=tail_box,
    )
    assert status == "SURVIVED"
    assert tail_box[0] is None


def test_timeout_keeps_the_childs_last_words(tmp_path):
    project, line = _spin_env(tmp_path)
    tail_box: list[str | None] = [None]
    status = forkserver.run_in_fork(
        project,
        _hang_mutant(line),
        ["tests/test_spinner.py::test_spin_returns_zero_for_zero"],
        timeout=2,
        install_mutation=_apply_from(project),
        child_output_tail=tail_box,
    )
    assert status == "TIMEOUT"
    assert tail_box[0] is not None
    # The hang's own location: pytest's faulthandler dump lands in the tail,
    # naming the module and the line that hung. The in-test stderr write
    # (`spin entered`) does NOT travel here -- pytest's capture folds it into
    # its report, and a hung child never gets to write that report. The dump
    # is the honest TIMEOUT evidence; see _hang_mutant's docstring.
    assert "sample/spinner.py" in tail_box[0]
    assert "in spin" in tail_box[0]


def test_warm_batch_surfaces_the_same_evidence(tmp_path):
    project, line = _price_env(tmp_path)
    linemap = run_coverage_pass(project, project / "sample")
    results = run_mutants(
        project,
        [_error_mutant(line), _survivor_mutant(line)],
        linemap,
        timeout=10,
    )
    by_status = {(r.status, r.child_output_tail) for r in results}
    assert any(
        status == "KILLED_BY_ERROR" and tail and "mutant speaks, then dies" in tail
        for status, tail in by_status
    )
    assert any(status == "SURVIVED" and tail is None for status, tail in by_status)


def test_warm_session_surfaces_the_same_evidence(tmp_path):
    project, line = _price_env(tmp_path)
    _, results = run_session(
        project,
        [_error_mutant(line)],
        project / "sample",
        timeout=10,
        probes=1,
    )
    assert results[0].status == "KILLED_BY_ERROR"
    assert results[0].child_output_tail is not None
    assert "mutant speaks, then dies" in results[0].child_output_tail


def test_subprocess_path_surfaces_stderr(tmp_path):
    project, line = _price_env(tmp_path)
    result = run_one(
        project,
        _error_mutant(line),
        linemap=run_coverage_pass(project, project / "sample"),
        timeout=10,
        python=sys.executable,
        use_fork=False,
    )
    assert result.status == "KILLED_BY_ERROR"
    assert result.child_output_tail is not None
    assert "mutant speaks, then dies" in result.child_output_tail


def test_record_carries_the_tail_without_touching_the_trace():
    result = Result(
        Mutant(
            id="sample/mathx.py:5:probe:0",
            module="sample/mathx.py",
            line=5,
            operator="probe",
            original="    return total",
            mutated="    return total / 0",
        ),
        "KILLED_BY_ERROR",
        1,
        0.1,
        killreason=TEST_ERRORED,
        child_output_tail="ZeroDivisionError: division by zero\n",
    )
    record = record_for(result)
    assert RECORD_SCHEMA == 5
    assert record["child_output_tail"] == "ZeroDivisionError: division by zero\n"
    # The plaintext trace stays one line per mutant, with no stderr in it.
    assert "stderr" not in render_line(record)


def test_schema4_records_upgrade_to_an_honest_none(tmp_path):
    result = Result(
        Mutant(
            id="sample/mathx.py:5:probe:0",
            module="sample/mathx.py",
            line=5,
            operator="probe",
            original="    return total",
            mutated="    return total / 0",
        ),
        "KILLED_BY_ERROR",
        1,
        0.1,
        killreason=TEST_ERRORED,
    )
    record = record_for(result)
    older = {**record, "schema": 4}
    older.pop("child_output_tail")
    path = tmp_path / "results.jsonl"
    path.write_text(json.dumps(older) + "\n")
    upgraded = read_jsonl(path)[0]
    assert upgraded["child_output_tail"] is None
    assert upgraded["killreason"] == "test_errored"


def test_cache_round_trips_the_tail(tmp_path):
    project, line = _price_env(tmp_path)
    cache = ResultCache(tmp_path / "cache.json")
    run_one(
        project,
        _error_mutant(line),
        linemap=run_coverage_pass(project, project / "sample"),
        timeout=10,
        python=sys.executable,
        use_fork=False,
        cache=cache,
    )
    cache.save()
    replayed = ResultCache(tmp_path / "cache.json")
    result = run_one(
        project,
        _error_mutant(line),
        linemap=run_coverage_pass(project, project / "sample"),
        timeout=10,
        python=sys.executable,
        use_fork=False,
        cache=replayed,
    )
    assert result.from_cache
    assert result.child_output_tail is not None
    assert "mutant speaks, then dies" in result.child_output_tail
