"""Regression for issue #123: an unresolvable node id must not cost verdicts.

The coverage pass records node ids from pytest's own mouth, so they resolve
again -- unless they cannot: a parametrized id baked from an object address,
or any id that has gone stale between the coverage pass and the mutant run
(a timestamped parametrization re-imported in a fresh process is the
deterministic case). Handing such an id back to pytest raises
``UsageError: not found: <id>``; the mutant's run exits 4 and reads
SUSPICIOUS -- and every other test it would have run is dragged down with it.

The contract, per the issue's acceptance criteria: unresolvable ids are
dropped with a warning naming them, and every other test still runs -- so a
mutant whose selection also contains resolvable ids still gets a real
verdict.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src"
FIXTURE = Path(__file__).parent / "fixtures" / "issue123_project"


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    return env


def test_missing_node_id_parser_extracts_every_named_id():
    """pytest lists every unresolvable id in one UsageError; the parser must
    recover all of them, in both spellings it emits."""
    from moonbuggy.forkserver import _missing_node_ids

    class _Error(Exception):
        pass

    error = _Error(
        "not found: tests/test_a.py::test_x\n(no match in any of [<Module>])",
        "found no collectors for tests/test_b.py::test_y",
        "unrelated usage complaint",
    )
    assert _missing_node_ids(error) == [
        "tests/test_a.py::test_x",
        "tests/test_b.py::test_y",
    ]


@pytest.mark.slow
def test_precollect_drops_unresolvable_ids_and_keeps_the_rest(tmp_path):
    """precollect with one resolvable and one unresolvable id must collect a
    session covering the resolvable id (not give up entirely), and warn
    naming the id it dropped."""
    driver = (
        "import sys\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        f"import os; os.chdir({str(FIXTURE)!r})\n"
        "from moonbuggy import forkserver as FS\n"
        "config = FS.prebuild_mutant_config([])\n"
        "assert config is not None, 'prebuild failed'\n"
        "session = FS.precollect(\n"
        "    config,\n"
        "    ['tests/test_issue123.py::no_such_test',\n"
        "     'tests/test_issue123.py::test_ok'],\n"
        ")\n"
        "assert session is not None, (\n"
        "    'precollect gave up entirely on one unresolvable id; the '\n"
        "    'resolvable tests it could have collected were lost with it')\n"
        "ids = {item.nodeid for item in session.items}\n"
        "assert 'tests/test_issue123.py::test_ok' in ids, ids\n"
        "assert not any('no_such_test' in i for i in ids), ids\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", driver],
        capture_output=True,
        text=True,
        timeout=300,
        env=_env(),
    )
    assert proc.returncode == 0, proc.stdout[-1500:] + proc.stderr[-1500:]
    assert "no_such_test" in proc.stderr, proc.stderr[-1500:]


@pytest.mark.slow
def test_precollect_all_unresolvable_still_returns_none(tmp_path):
    """With nothing left to collect, precollect must still return None so the
    caller falls back, exactly as before this fix."""
    driver = (
        "import sys, warnings\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        f"import os; os.chdir({str(FIXTURE)!r})\n"
        "from moonbuggy import forkserver as FS\n"
        "config = FS.prebuild_mutant_config([])\n"
        "assert config is not None, 'prebuild failed'\n"
        "session = FS.precollect(config, ['tests/test_issue123.py::no_such_test'])\n"
        "assert session is None, 'precollect should fail when nothing resolves'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", driver],
        capture_output=True,
        text=True,
        timeout=300,
        env=_env(),
    )
    assert proc.returncode == 0, proc.stdout[-1500:] + proc.stderr[-1500:]


@pytest.mark.slow
def test_serial_path_drops_stale_ids_and_still_verdicts(tmp_path):
    """The acceptance run from the issue: the fixture with the three
    parameter shapes produces a real verdict (KILLED) for the mutant they
    cover, on the serial subprocess path where every run re-imports the test
    modules and the timestamped id has gone stale."""
    output = tmp_path / "out"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "moonbuggy.cli",
            "--no-cache",
            "--quiet",
            "--flaky-probe",
            "0",
            "--output-dir",
            str(output),
            "--timeout",
            "30",
            # One xdist worker opts out of the warm fork session, so every
            # mutant run is a fresh process whose re-import regenerates the
            # timestamped parameter -- the stale-id shape the fork paths
            # cannot produce.
            "-n",
            "1",
        ],
        cwd=FIXTURE,
        capture_output=True,
        text=True,
        timeout=600,
        env=_env(),
    )
    # Exit 0: the mutant is KILLED, so there are no findings to report. Any
    # nonzero exit here carries stderr explaining why.
    assert proc.returncode == 0, proc.stderr[-2000:]

    lines = (output / "results.jsonl").read_text().splitlines()
    statuses = [json.loads(line)["status"] for line in lines if line.strip()]
    assert statuses, "moonbuggy produced no results"
    assert "SUSPICIOUS" not in statuses, (
        "an unresolvable node id collapsed the mutant's run to "
        f"SUSPICIOUS (execution_crash); statuses were {statuses}"
    )
    assert "KILLED" in statuses, statuses
    # The warning must name what was dropped, not swallow it silently.
    assert "test_t[" in proc.stderr, proc.stderr[-2000:]
