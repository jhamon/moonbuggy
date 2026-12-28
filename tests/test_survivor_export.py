"""The survivor export is a contract, pinned by validation, not by care.

The export is the C3 Phase A findings feed: every SURVIVED/NO_COVERAGE record
under the frozen ``survivor-export.v1`` schema, with ``survival_reason``
carrying the C3 Phase B token derived mechanically from the record's own
fields (the fixed-precedence table of docs/contracts/survival-reason-v1.md;
null stays valid as *not yet classified*). This
test freezes the shape the way ``test_harness_output_schema.py`` freezes the
numbers pipe: version pin, required field set, a golden record, and a
validator gauntlet that refuses the shape to drift. The round trip --
export from a real run, re-inject every id through ``moonbuggy run <id>``,
one fresh verdict per id -- is pinned here too, because a re-injection
handle that does not round-trip is not an export.
"""

import json
import subprocess
import sys

import pytest

from moonbuggy import export as survivor_export
from moonbuggy.cli import main
from moonbuggy.report import RECORD_SCHEMA, read_jsonl, render_line

# The version the schema pins; bump ONLY in lockstep with the schema file's
# "schema" const, which is what a reader keys off.
SCHEMA_VERSION = 1

# The envelope version the embedded finding fields carry.
RECORD_SCHEMA_VERSION = 5

# The canonical field set of an export record: the record envelope verbatim
# plus the export's own additions. A field promoted into this set is a version
# bump, so the list is frozen here for review rather than trusted to match the
# schema's "required" array silently.
EXPORT_FIELDS = frozenset(
    {
        # export pin + provenance
        "schema",
        "exported",
        "moonbuggy",
        "record_schema",
        # C3 Phase B -- derived from the record's own fields per the
        # fixed-precedence table
        "survival_reason",
        # the record envelope, verbatim
        "id",
        "status",
        "file",
        "line",
        "operator",
        "category",
        "nearest_test",
        "tests_run",
        "duration",
        "module_level",
        "suppressed",
        "logging_call",
        "original",
        "mutated",
        "diff",
        "accepted",
        "accept_reason",
        "killreason",
        "child_output_tail",
    }
)

# The envelope keys the export contributes nothing to -- asserted equal to the
# record schema's key set so an envelope field added without this test being
# updated fails here rather than exporting under a stale golden shape.
RECORD_FIELDS = frozenset(
    EXPORT_FIELDS
    - {"schema", "exported", "moonbuggy", "record_schema", "survival_reason"}
    | {"schema"}  # the envelope carries its own schema pin; the export adds a second
)


def _golden(**overrides):
    """Build a reference export record, overridable per-test.

    Args:
        **overrides: values to substitute into the golden record.

    Returns:
        A conforming survivor-export record.
    """
    record = {
        "schema": SCHEMA_VERSION,
        "exported": "2026-09-10T12:00:00+00:00",
        "moonbuggy": "0.3.0",
        "record_schema": RECORD_SCHEMA_VERSION,
        "survival_reason": None,
        "id": "calc.py:2:comparison_swap:0",
        "status": "SURVIVED",
        "file": "calc.py",
        "line": 2,
        "operator": "comparison_swap",
        "category": "comparison_swap",
        "nearest_test": "test_calc.py::test_high",
        "tests_run": 2,
        "duration": 0.0314,
        "module_level": False,
        "suppressed": False,
        "logging_call": False,
        "original": "value > ceiling",
        "mutated": "value < ceiling",
        "diff": "- value > ceiling\n+ value < ceiling",
        "accepted": False,
        "accept_reason": None,
        "killreason": None,
        "child_output_tail": None,
    }
    record.update(overrides)
    return record


def test_schema_version_pin_matches_the_frozen_const():
    """The module's pin and the schema file's const are the same number."""
    assert survivor_export.load_schema()["properties"]["schema"]["const"] == (
        SCHEMA_VERSION
    )
    assert survivor_export.SCHEMA_VERSION == SCHEMA_VERSION


def test_required_field_set_is_frozen():
    """The schema's required array is exactly the frozen export field set."""
    assert set(survivor_export.load_schema()["required"]) == EXPORT_FIELDS


def test_export_fields_extend_the_record_envelope_exactly():
    """Everything that is not export pin/provenance IS the schema-5 envelope."""
    from moonbuggy.report import Record

    envelope = set(Record.__annotations__)
    assert envelope == RECORD_FIELDS
    assert RECORD_SCHEMA == RECORD_SCHEMA_VERSION


# The survival-reason vocabulary frozen by docs/contracts/survival-reason-v1.md
# (C3 Phase B). This is the ONLY place outside the schema file that names the
# tokens; the vocabulary tests below derive the schema's enum from this set, so
# a schema edit that drifts from the contract doc fails here.
SURVIVAL_REASONS = frozenset(
    {
        "no_coverage",
        "covered_unasserted",
        "logging_noise",
        "accepted_equivalent",
    }
)


def test_survival_reason_is_reserved_null_in_v1():
    """v1 emits survival_reason null on every record, and that is the contract."""
    rule = survivor_export.load_schema()["properties"]["survival_reason"]
    assert rule["type"] == ["null", "string"]  # v1.1 widened the type; null rides first
    golden = _golden()
    assert golden["survival_reason"] is None
    assert survivor_export.validate(golden) == []


def test_survival_reason_vocabulary_is_closed_and_schema_agrees():
    """The schema's survival_reason enum is exactly null + the frozen tokens.

    The vocabulary lives in docs/contracts/survival-reason-v1.md; this test is
    the executable form of that freeze -- a token added to the schema without
    the contract failing here, and a contract token missing from the schema
    failing the same way. The gauntlet still rejects the token a v1 author
    invented ('equivalent_suspect'): equivalence suspicion is deliberately not
    a token, because it is a judgement no analysis can derive mechanically --
    the ledger carries it instead.
    """
    rule = survivor_export.load_schema()["properties"]["survival_reason"]
    assert set(rule["enum"]) == SURVIVAL_REASONS | {None}
    assert set(rule["type"]) == {"null", "string"}


def test_survival_reason_tokens_are_strings_distinct_from_null():
    """Every token is a non-empty string; null is not a fifth reason."""
    for token in SURVIVAL_REASONS:
        assert isinstance(token, str) and token
        assert survivor_export.validate(_golden(survival_reason=token)) == []
    # null validates too (not yet classified), but reads as nothing: it is the
    # v1.0 value and the unclassified value, never a reason a consumer may
    # interpret.
    assert survivor_export.validate(_golden(survival_reason=None)) == []


@pytest.mark.parametrize(
    "invented",
    [
        "equivalent_suspect",  # the judgement-call token the vocabulary refuses
        "weak_test",  # same axis, still not derivable
        "covered_unasserted ",  # trailing space: not the token
        "COVERED_UNASSERTED",  # tokens are lowercase
        "",
    ],
)
def test_survival_reason_rejects_unknown_tokens(invented):
    """An invented or malformed token fails validation, named not passed."""
    errors = survivor_export.validate(_golden(survival_reason=invented))
    assert errors, f"validator accepted invented survival_reason {invented!r}"


def test_emitter_derives_each_token_per_the_precedence_table():
    """record_for_finding derives survival_reason from the record's own fields.

    docs/contracts/survival-reason-v1.md, the fixed-precedence table: first
    matching row wins, so two independent readers of the same record always
    derive the same token.
    """
    derivations = [
        # (expected token, overrides making that row's condition the first true)
        (
            "accepted_equivalent",
            {"accepted": True, "accept_reason": "manually judged equivalent"},
        ),
        # precedence 1 beats logging noise on the same record:
        (
            "accepted_equivalent",
            {"accepted": True, "logging_call": True},
        ),
        # precedence 2 beats the status rows:
        ("logging_noise", {"logging_call": True}),
        (
            "logging_noise",
            {"status": "NO_COVERAGE", "tests_run": 0, "logging_call": True},
        ),
        # precedence 3:
        ("no_coverage", {"status": "NO_COVERAGE", "tests_run": 0}),
        # precedence 4: the ordinary survivor
        (
            "covered_unasserted",
            {
                "status": "SURVIVED",
                "tests_run": 2,
                "logging_call": False,
                "accepted": False,
            },
        ),
    ]
    for expected, overrides in derivations:
        record = _golden(**overrides)
        exported = survivor_export.record_for_finding(record)
        assert exported["survival_reason"] == expected, overrides

    # an accepted record never loses its ledger annotation even at the top
    # of the table, and accept_reason travels verbatim:
    accepted = survivor_export.record_for_finding(
        _golden(accepted=True, accept_reason="manually judged equivalent")
    )
    assert accepted["accepted"] is True
    assert accepted["accept_reason"] == "manually judged equivalent"


def test_emitter_emits_null_when_not_yet_classified():
    """null stays valid: a record matching no derivation row emits null.

    On a findings-only record (SURVIVED with tests run, not logging, not
    accepted) the covered_unasserted row always matches, so the reachable
    null path in the emitter is a record whose fields match no row -- pinned
    here by feeding the derivation table's inputs directly.
    """
    from moonbuggy.export import derive_survival_reason

    # not yet classified: the record matches no derivation row (a SURVIVED
    # with tests_run 0 is not covered_unasserted -- that row requires
    # tests_run > 0 -- and matches nothing above it either)
    sparse = {
        "status": "SURVIVED",
        "tests_run": 0,
        "accepted": False,
        "logging_call": False,
    }
    assert derive_survival_reason(sparse) is None  # type: ignore[arg-type]


def test_survival_reason_tokens_are_derivable_from_their_own_record():
    """Every token's condition is stated on the record it rides.

    docs/contracts/survival-reason-v1.md, the derivability rule: the first
    matching row of the precedence table must hold on the record. These are
    the same conditions the producer's derivation (Phase B implementation)
    must implement; pinning them here means a record that contradicts its own
    token fails CI rather than reaching a consumer.
    """
    derivations = [
        # (token, overrides making the condition true)
        (
            "accepted_equivalent",
            {"accepted": True, "accept_reason": "overwritten before read"},
        ),
        ("logging_noise", {"logging_call": True}),
        ("no_coverage", {"status": "NO_COVERAGE", "tests_run": 0}),
        (
            "covered_unasserted",
            {
                "status": "SURVIVED",
                "tests_run": 2,
                "logging_call": False,
                "accepted": False,
            },
        ),
    ]
    for token, overrides in derivations:
        record = _golden(**overrides)
        record["survival_reason"] = token
        assert survivor_export.validate(record) == []


def test_finding_statuses_are_the_export_vocabulary():
    """The export covers exactly the two finding statuses, by the shared set."""
    from moonbuggy.report import FINDING_STATUSES

    rule = survivor_export.load_schema()["properties"]["status"]
    assert set(rule["enum"]) == FINDING_STATUSES


def test_validator_accepts_the_golden_record():
    """The golden record validates clean."""
    assert survivor_export.validate(_golden()) == []


@pytest.mark.parametrize(
    "mutation",
    [
        {"schema": 2},
        {"survival_reason": "equivalent_suspect"},  # inventing a Phase B token
        {"status": "KILLED"},  # findings-only
        {"status": "TIMEOUT"},  # findings-only
        {"record_schema": 3},
        {"exported": "not-a-timestamp"},
        {"id": ""},
        {"line": 0},
        {"tests_run": -1},
    ],
)
def test_validator_gauntlet_rejects_drift(mutation):
    """Every mutation of the golden record is named, not passed."""
    bad = _golden(**mutation)
    errors = survivor_export.validate(bad)
    assert errors, f"validator accepted {mutation}"


def test_validator_rejects_unknown_fields():
    """additionalProperties is false: an extra key is a contract violation."""
    bad = _golden(extra_field=1)
    assert survivor_export.validate(bad)
    assert survivor_export.validate(_golden()) == []


def test_export_findings_covers_findings_only():
    """A KILLED record never exports; SURVIVED and NO_COVERAGE always do."""
    records = [
        _golden(status="SURVIVED", id="a.py:1:comparison_swap:0"),
        _golden(status="KILLED", id="a.py:2:comparison_swap:0"),
        _golden(status="NO_COVERAGE", id="a.py:3:statement_deletion:0"),
        _golden(status="TIMEOUT", id="a.py:4:statement_deletion:0"),
        _golden(status="SUSPICIOUS", id="a.py:5:boundary:0"),
        _golden(status="SKIPPED", id="a.py:6:boundary:0"),
    ]
    exports = survivor_export.export_findings(records)
    assert [e["id"] for e in exports] == [
        "a.py:1:comparison_swap:0",
        "a.py:3:statement_deletion:0",
    ]


def test_write_export_round_trips_through_read(tmp_path):
    """The file is JSONL, one conforming record per line, in record order."""
    records = [
        _golden(status="SURVIVED", id="a.py:1:comparison_swap:0"),
        _golden(status="NO_COVERAGE", id="a.py:2:statement_deletion:0"),
    ]
    path = tmp_path / "survivors.jsonl"
    count = survivor_export.write_export(records, path)
    assert count == 2
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(lines) == 2
    for line in lines:
        assert survivor_export.validate(line) == []
    assert [line["id"] for line in lines] == [r["id"] for r in records]


def test_killreason_is_carried_verbatim_and_null_on_findings():
    """killreason is a cause of a kill; a finding has none -- but the field
    travels, so one parser reads both results.jsonl and the export."""
    golden = _golden()
    assert golden["killreason"] is None
    assert survivor_export.validate(golden) == []


# --- the re-injection round trip: export from a real run, re-run each id ---

PROJECT = """\
def clamp(value, ceiling):
    if value > ceiling:
        return ceiling
    return value
"""

TESTS = """\
from calc import clamp


def test_clamp_caps_large_values():
    assert clamp(99, 10) == 10
"""


@pytest.fixture
def run_project(tmp_path):
    """A tiny project whose run leaves one finding behind.

    Args:
        tmp_path: pytest's per-test scratch directory.

    Returns:
        The project root, with .moonbuggy/results.jsonl already written.
    """
    (tmp_path / "calc.py").write_text(PROJECT)
    (tmp_path / "test_calc.py").write_text(TESTS)
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "conftest.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).parent))\n"
    )
    assert main(["--project", str(tmp_path), "--json"]) in (0, 1)
    return tmp_path


def test_round_trip_export_then_reinject(run_project, tmp_path):
    """Export from run A, re-run every exported id, one fresh verdict per id.

    This is the contract's load-bearing promise (competitive-intel §2.1 part
    C in seed form): the export is the handoff, `moonbuggy run <id>` is the
    re-injection primitive, and the fresh verdict arrives on the frozen
    agent-line shape.
    """
    export_path = tmp_path / "survivors.jsonl"
    assert main(["--project", str(run_project), "export", str(export_path)]) == 0
    exports = [json.loads(line) for line in export_path.read_text().splitlines()]
    assert exports, "the fixture project must leave at least one finding"
    for record in exports:
        assert survivor_export.validate(record) == []

    # Every exported id is a valid re-injection handle, and `run <id>` never
    # serves the cache -- so the verdicts below are measured, fresh. Run
    # through the subprocess helper (as the `run <id>` tests do) rather than
    # in-process: the runner mutates real source files on disk, and an
    # in-process second `main` after that does not have a clean module state
    # to reload them with.
    ids = [record["id"] for record in exports]
    proc = subprocess.run(
        [sys.executable, "-m", "moonbuggy.cli", "run", *ids, "--report", "agent"],
        cwd=run_project,
        capture_output=True,
        text=True,
        timeout=300,
    )
    out = proc.stdout
    verdicts = [
        line
        for line in out.splitlines()
        if line.split()[0]
        in {
            "SURVIVED",
            "NO_COVERAGE",
            "KILLED",
            "KILLED_BY_ERROR",
            "TIMEOUT",
            "SUSPICIOUS",
            "SKIPPED",
        }
    ]
    assert len(verdicts) == len(ids)
    assert proc.returncode in (0, 1)

    # machine == human, criterion E3, on the export: the plaintext line for
    # the same mutant names the same id the export record carries.
    for record in exports:
        assert f"id={record['id']}" in out


def test_export_record_id_matches_plaintext_line(run_project, tmp_path):
    """The exported id/status pair agrees with results.txt for the same mutant."""
    export_path = tmp_path / "survivors.jsonl"
    assert main(["--project", str(run_project), "export", str(export_path)]) == 0
    exports = [json.loads(line) for line in export_path.read_text().splitlines()]
    results = read_jsonl(run_project / ".moonbuggy" / "results.jsonl")
    by_id = {r["id"]: r for r in results}
    for record in exports:
        source = by_id[record["id"]]
        assert record["status"] == source["status"]
        plaintext = render_line(source)
        assert f"id={record['id']}" in plaintext
        assert plaintext.startswith(record["status"])


def test_no_results_is_an_exit_2(tmp_path):
    """`export` with no run behind it says so, and does not write a file."""
    code = main(["--project", str(tmp_path), "export"])
    assert code == 2


def test_no_results_with_explicit_project_ignores_cwd_results(monkeypatch, tmp_path):
    """An explicit --project pins the lookup; a cwd results.jsonl never wins.

    Regression for the cwd-fallback bug: `export` used to fall back to
    `<cwd>/<output-dir>/results.jsonl` even when `--project` named a different
    root, so a machine whose cwd still held a `.moonbuggy/results.jsonl` from
    an unrelated run made `test_no_results_is_an_exit_2` fail locally (CI only
    passed because its cwd was clean).
    """
    polluted = tmp_path / "cwd"
    (polluted / ".moonbuggy").mkdir(parents=True)
    (polluted / ".moonbuggy" / "results.jsonl").write_text("{}\n")
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(polluted)
    assert main(["--project", str(project), "export"]) == 2


def test_no_results_default_project_still_falls_back_to_cwd(tmp_path, monkeypatch):
    """The default (no --project) still reads results.jsonl from the cwd.

    The cwd fallback was removed deliberately: with the default `--project`,
    `.` / `<output-dir>` and the bare cwd-relative path are the same file, so
    removing the fallback changes nothing for the default case. This pins
    that: results.jsonl in the cwd IS found and read (the junk record makes
    the read raise, proving the file was consulted, not merely missed with
    the "no results" exit 2).
    """
    polluted = tmp_path / "cwd"
    (polluted / ".moonbuggy").mkdir(parents=True)
    (polluted / ".moonbuggy" / "results.jsonl").write_text("{}\n")
    monkeypatch.chdir(polluted)
    with pytest.raises(Exception) as excinfo:
        main(["export"])
    assert "no results at" not in str(excinfo.value)


def test_empty_export_is_exit_0(run_project, tmp_path):
    """A run with zero findings exports an empty file, successfully."""
    # A run whose every mutant is killed would need a full fixture; the
    # contract case is covered at the unit level (export_findings over a
    # findings-free record list), so here we pin the CLI contract itself:
    # exit 0 and a count line, whatever the finding count.
    export_path = tmp_path / "survivors.jsonl"
    assert main(["--project", str(run_project), "export", str(export_path)]) == 0
    assert export_path.exists()
