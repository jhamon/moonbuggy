"""Issue #125: a child killed by a signal is reported with that signal.

A signal death leaves no exit code: the forked child never writes its
payload, so `_status_from` can only answer SUSPICIOUS -- and before this
fix, the signal itself was invisible. The wait status the reaping waitpid
returns DOES name it, so every reap site now appends one ``[signal]`` line
to the evidence tail that already travels with the actionable statuses
(#126's channel). No new status keyword, no new killreason token, no new
JSONL field: the signal rides the documented free-text tail, on record
schema 5 as it stands.
"""

import json
import sys
from pathlib import Path

import pytest

from moonbuggy import forkserver
from moonbuggy.cache import ResultCache
from moonbuggy.coverage_pass import run_coverage_pass
from moonbuggy.forkserver import run_in_fork
from moonbuggy.mutant import Mutant
from moonbuggy.report import RECORD_SCHEMA, record_for, render_line
from moonbuggy.runner import Result, run_mutants, run_one, run_session

# Same import-for-its-side-effect contract as test_stderr_capture.py: the
# cold-fork children below inherit pytest from the parent instead of
# importing it per child.
forkserver.warm_up()

pytestmark = pytest.mark.slow

SIGSEGV = 11


def _segv_env(tmp_path: Path) -> tuple[Path, int]:
    """A one-test project whose one line mutates into a guaranteed SIGSEGV.

    The mutated line is what the issue's own reproduction suggests --
    ``os.kill(os.getpid(), SIGSEGV)`` -- standing in for the framework-level
    crashes (Security.framework, SystemConfiguration) that motivated #125 on
    macOS: what matters here is the *reporting* of a signal death, not which
    framework delivered it.

    Returns:
        (project root, 1-based line number of the ``return total`` line).
    """
    project = tmp_path / "segvproj"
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


def _segv_mutant(line: int) -> Mutant:
    """The mutation that kills the child with SIGSEGV when the test runs.

    Unindented like every mutant here: `replace_line` restores the target
    line's indentation, so a pre-indented body would be double-indented.
    """
    return Mutant(
        id=f"sample/mathx.py:{line}:probe:0",
        module="sample/mathx.py",
        line=line,
        operator="probe",
        original="    return total",
        mutated="import os, signal; os.kill(os.getpid(), signal.SIGSEGV)",
    )


def _survivor_mutant(line: int) -> Mutant:
    """The mutation no test notices -- proves the note is absent without one."""
    return Mutant(
        id=f"sample/mathx.py:{line}:probe:0",
        module="sample/mathx.py",
        line=line,
        operator="probe",
        original="    return total",
        mutated="return total + 0",
    )


def _apply_from(project: Path):
    """The install callback `run_in_fork` needs, bound to this project."""

    def apply(mutant: Mutant) -> None:
        from moonbuggy.inmemory import install

        install(str((project / mutant.module).resolve()), mutant.line, mutant.mutated)

    return apply


# ── The note itself (fast) ──────────────────────────────────────────────────


def test_signal_note_names_the_signal():
    note = forkserver._signal_note(SIGSEGV)
    assert note == "[signal] terminated by SIGSEGV (11)"


def test_note_from_waitstatus_reads_a_real_signal_death():
    # A raw waitstatus of 11 IS what the kernel returns for a child killed
    # by signal 11 (WIFSIGNALED/WTERMSIG both read the low 7 bits), so this
    # needs no fork to be exact.
    raw = SIGSEGV
    assert forkserver._note_from_waitstatus(raw) == (
        "[signal] terminated by SIGSEGV (11)"
    )


def test_note_from_waitstatus_is_none_for_a_clean_exit():
    assert forkserver._note_from_waitstatus(256) is None  # exit code 1


def test_signal_note_attaches_to_a_silent_childs_tail():
    # A signal-killed child often writes NOTHING -- the note alone must be
    # the tail, not None, or the reader learns nothing (#125's whole point).
    raw = SIGSEGV
    assert forkserver._with_signal_note(None, raw) == (
        "[signal] terminated by SIGSEGV (11)"
    )


def test_signal_note_appends_after_the_stream_sections():
    raw = SIGSEGV
    assert forkserver._with_signal_note("[stderr]\nboom", raw) == (
        "[stderr]\nboom\n[signal] terminated by SIGSEGV (11)"
    )


def test_exit_status_adds_no_note():
    raw = 72 << 8  # exit code 72 (TESTS_ERRORED), not a signal
    assert forkserver._with_signal_note("[stderr]\nboom", raw) == "[stderr]\nboom"


def test_record_stays_on_schema_5_with_the_note_in_the_tail():
    result = Result(
        Mutant(
            id="sample/mathx.py:5:probe:0",
            module="sample/mathx.py",
            line=5,
            operator="probe",
            original="    return total",
            mutated="import os, signal; os.kill(os.getpid(), signal.SIGSEGV)",
        ),
        "SUSPICIOUS",
        1,
        0.1,
        child_output_tail="[signal] terminated by SIGSEGV (11)",
    )
    record = record_for(result)
    assert RECORD_SCHEMA == 5
    assert record["status"] == "SUSPICIOUS"
    assert record["child_output_tail"] == "[signal] terminated by SIGSEGV (11)"
    # The plaintext trace stays one line per mutant; the signal lives in the
    # tail, which `moonbuggy show` prints, not in the trace.
    assert "SIGSEGV" not in render_line(record)


# ── Every runner path (slow: real forks/subprocesses) ───────────────────────


def test_cold_fork_signal_death_names_the_signal(tmp_path):
    project, line = _segv_env(tmp_path)
    tail_box: list[str | None] = [None]
    status = run_in_fork(
        project,
        _segv_mutant(line),
        ["tests/test_mathx.py::test_sums_prices"],
        timeout=10,
        install_mutation=_apply_from(project),
        child_output_tail=tail_box,
    )
    # A signal death is no honest verdict: the same SUSPICIOUS it always was,
    # now with the signal named (#125's acceptance criterion).
    assert status == "SUSPICIOUS"
    assert tail_box[0] is not None
    assert tail_box[0].endswith("[signal] terminated by SIGSEGV (11)")


def test_cold_fork_survivor_carries_no_signal_note(tmp_path):
    project, line = _segv_env(tmp_path)
    tail_box: list[str | None] = ["sentinel"]
    status = run_in_fork(
        project,
        _survivor_mutant(line),
        ["tests/test_mathx.py::test_sums_prices"],
        timeout=10,
        install_mutation=_apply_from(project),
        child_output_tail=tail_box,
    )
    assert status == "SURVIVED"
    assert tail_box[0] is None  # replaced, not left holding the sentinel


def test_warm_session_signal_death_names_the_signal(tmp_path):
    project, line = _segv_env(tmp_path)
    _, results = run_session(
        project,
        [_segv_mutant(line)],
        project / "sample",
        timeout=10,
        probes=1,
    )
    assert results[0].status == "SUSPICIOUS"
    assert results[0].child_output_tail is not None
    assert results[0].child_output_tail.endswith("[signal] terminated by SIGSEGV (11)")


def test_warm_batch_signal_death_names_the_signal(tmp_path):
    project, line = _segv_env(tmp_path)
    linemap = run_coverage_pass(project, project / "sample")
    results = run_mutants(
        project,
        [_segv_mutant(line), _survivor_mutant(line)],
        linemap,
        timeout=10,
    )
    by_status = {(r.status, r.child_output_tail) for r in results}
    assert any(
        status == "SUSPICIOUS"
        and tail
        and tail.endswith("[signal] terminated by SIGSEGV (11)")
        for status, tail in by_status
    )
    assert any(status == "SURVIVED" and tail is None for status, tail in by_status)


def test_subprocess_path_signal_death_names_the_signal(tmp_path):
    project, line = _segv_env(tmp_path)
    result = run_one(
        project,
        _segv_mutant(line),
        linemap=run_coverage_pass(project, project / "sample"),
        timeout=10,
        python=sys.executable,
        use_fork=False,
    )
    assert result.status == "SUSPICIOUS"
    assert result.child_output_tail is not None
    assert result.child_output_tail.endswith("[signal] terminated by SIGSEGV (11)")


def test_cache_round_trips_the_signal_note(tmp_path):
    project, line = _segv_env(tmp_path)
    cache = ResultCache(tmp_path / "cache.json")
    run_one(
        project,
        _segv_mutant(line),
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
        _segv_mutant(line),
        linemap=run_coverage_pass(project, project / "sample"),
        timeout=10,
        python=sys.executable,
        use_fork=False,
        cache=replayed,
    )
    assert result.from_cache
    assert result.child_output_tail is not None and result.child_output_tail.endswith(
        "[signal] terminated by SIGSEGV (11)"
    )


def test_jsonl_record_round_trip_carries_the_note(tmp_path):
    # The channel is the existing free-text tail field: write a record shaped
    # exactly as the runners now emit it and read it back byte-identical.
    record = {
        "schema": RECORD_SCHEMA,
        "id": "sample/mathx.py:5:probe:0",
        "status": "SUSPICIOUS",
        "killreason": None,
        "child_output_tail": "[stderr]\nboom\n[signal] terminated by SIGSEGV (11)",
    }
    path = tmp_path / "results.jsonl"
    path.write_text(json.dumps(record) + "\n")
    from moonbuggy.report import read_jsonl

    loaded = read_jsonl(path)[0]
    assert loaded["child_output_tail"].endswith("[signal] terminated by SIGSEGV (11)")
