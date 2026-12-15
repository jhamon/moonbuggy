"""Fast unit tests of CLI behaviour that need no subprocess.

`test_cli.py` proves moonbuggy end-to-end by spawning a real pytest
subprocess per mutant, which is why it carries `pytestmark = pytest.mark.slow`
and is deselected by the default gate. The tests here exercise `cli.py`
functions directly, in-process, so they belong outside that mark and run on
every plain `pytest` invocation.
"""

import argparse
import io
import json
import subprocess
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from moonbuggy.accepted import load
from moonbuggy.cli import (
    _build_parser,
    _clock,
    _display_path,
    _harden_streams,
    _measurable_fd,
    _operators,
    _prepare_cache,
    _settled_line,
    main,
)
from moonbuggy.mutant import Mutant
from moonbuggy.operators import DEFAULT_TIER, tier_members
from moonbuggy.report import FINDING_STATUSES, STATUS_KEYWORDS
from moonbuggy.runner import Result


@pytest.mark.parametrize(
    ("statuses", "warning"),
    [
        (("SUSPICIOUS", "SUSPICIOUS"), "2 of 2 attempted mutants"),
        (("TIMEOUT", "SUSPICIOUS", "SKIPPED"), "2 of 2 attempted mutants"),
        (("SUSPICIOUS", "TIMEOUT", "KILLED"), "2 of 3 attempted mutants"),
        (("TIMEOUT", "KILLED"), None),
        (("SKIPPED", "SKIPPED"), None),
    ],
)
def test_run_warns_when_most_attempted_mutants_have_no_verdict(
    tmp_path, monkeypatch, capsys, statuses, warning
):
    # Supply runner results to the real CLI reporting path without running
    # a test subprocess for each mutant.
    src = tmp_path / "src" / "demo"
    src.mkdir(parents=True)
    (src / "__init__.py").write_text(
        "def compute(n):\n    a = n + 1\n    b = a * 2\n    return b - 3\n",
        encoding="utf-8",
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_demo.py").write_text(
        "def test_nothing():\n    pass\n", encoding="utf-8"
    )

    def execute(**kwargs):
        mutants = kwargs["mutants"]
        assert len(mutants) >= len(statuses)
        results = [
            Result(mutant, status, tests_run=1, duration=0.01)
            for mutant, status in zip(mutants[: len(statuses)], statuses, strict=True)
        ]
        return kwargs["output_dir"] / "results.jsonl", results

    monkeypatch.setattr("moonbuggy.cli.exec._execute_mutants", execute)
    assert main(["--project", str(tmp_path), "--json", "--quiet", "--no-cache"]) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["exit_code"] == 0
    assert summary["total"] == len(statuses)
    if warning is None:
        assert "attempted mutants" not in captured.err
    else:
        assert warning in captured.err


def test_run_warns_when_every_mutant_is_skipped(tmp_path, monkeypatch, capsys):
    # An all-SKIPPED run measured nothing. It still exits 0 -- the gate only
    # answers for findings -- but the warning must distinguish it from a run
    # that attempted everything and found nothing.
    src = tmp_path / "src" / "demo"
    src.mkdir(parents=True)
    (src / "__init__.py").write_text(
        "def compute(n):\n    a = n + 1\n    b = a * 2\n    return b - 3\n",
        encoding="utf-8",
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_demo.py").write_text(
        "def test_nothing():\n    pass\n", encoding="utf-8"
    )

    def execute(**kwargs):
        mutants = kwargs["mutants"]
        assert len(mutants) >= 2
        results = [
            Result(mutant, "SKIPPED", tests_run=0, duration=0.0)
            for mutant in mutants[:2]
        ]
        return kwargs["output_dir"] / "results.jsonl", results

    monkeypatch.setattr("moonbuggy.cli.exec._execute_mutants", execute)
    assert main(["--project", str(tmp_path), "--json", "--quiet", "--no-cache"]) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["exit_code"] == 0
    assert summary["total"] == 2
    assert "all 2 mutants were skipped" in captured.err
    assert "nothing was measured" in captured.err


def test_harden_streams_makes_encoding_errors_non_fatal(monkeypatch):
    """A source byte stdout cannot encode must degrade, never kill the run."""
    stream = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="strict")
    monkeypatch.setattr("sys.stdout", stream)
    monkeypatch.setattr("sys.stderr", stream)
    _harden_streams()
    assert stream.errors == "backslashreplace"
    print("café")  # would raise UnicodeEncodeError before hardening


def test_interrupt_returns_130_not_a_traceback(monkeypatch):
    """Ctrl-C is an anticipated ending, so it gets a message and a code."""

    def _boom(_args):
        raise KeyboardInterrupt

    monkeypatch.setattr("moonbuggy.cli._run", _boom)
    assert main([]) == 130


@pytest.mark.parametrize(
    ("argv", "key", "expected"),
    [
        (["--output-dir", "other", "why", "id"], "output_dir", "other"),
        (
            ["--pytest-arg=--ignore=tests/integration", "why", "id"],
            "pytest_arg",
            ["--ignore=tests/integration"],
        ),
        (["--timeout", "60", "run", "id"], "timeout", 60),
        (["--json", "operators"], "json", True),
        (["--output-dir", "other", "export"], "output_dir", "other"),
        (["--flaky-probe", "1", "why", "id"], "flaky_probe", 1),
        (["--jobs", "0", "run", "id"], "jobs", 0),
        (["--include-logging-mutants", "why", "id"], "include_logging_mutants", True),
        (
            ["--logger-name", "audit", "run", "id", "--logger-name", "report"],
            "logger_name",
            ["audit", "report"],
        ),
        (
            ["--pytest-arg=-q", "why", "id", "--pytest-arg=-s"],
            "pytest_arg",
            ["-q", "-s"],
        ),
    ],
)
def test_shared_options_are_kept_before_subcommands(argv, key, expected):
    assert getattr(_build_parser().parse_args(argv), key) == expected


def test_a_later_scalar_option_wins_and_subcommand_defaults_stay_the_same():
    parser = _build_parser()
    args = parser.parse_args(
        ["--output-dir", "left", "why", "id", "--output-dir", "right"]
    )
    assert args.output_dir == "right"
    assert args.flaky_probe == 0
    assert parser.parse_args(["run", "id"]).jobs == 1
    root = parser.parse_args(["--output-dir", "why"])
    assert root.output_dir == "why"
    assert root.jobs == 0
    assert root.flaky_probe == 1


def test_report_flag_rejects_an_unknown_value():
    """argparse's own validation, pinned so a typo fails fast and clearly."""
    with pytest.raises(SystemExit):
        main(["--report", "fancy"])


def test_the_clock_reads_as_minutes_and_seconds():
    # M:SS, the shape the spec's progress and milestone lines show.
    assert _clock(7) == "0:07"
    assert _clock(65.9) == "1:05"


def test_the_milestone_line_names_the_counts_and_the_clock():
    # The greppable stand-in for a live region that is not being drawn.
    counts = Counter({"KILLED": 9, "SURVIVED": 2})
    assert (
        _settled_line(11, 22, counts, 5.0)
        == "moonbuggy: 11/22 settled -- 9 killed, 2 survived, 0:05"
    )


def test_the_milestone_line_survives_having_nothing_to_report():
    assert _settled_line(0, 22, Counter(), 0.0) == "moonbuggy: 0/22 settled, 0:00"


def test_a_non_terminal_stream_has_no_measurable_width():
    # None means "no measurement", which resolve_width distinguishes from a
    # measured 80 -- a StringIO has neither a size nor an fd to ask about.
    assert _measurable_fd(io.StringIO()) is None


def test_display_path_renders_the_short_relative_path():
    # The common case, and the one the frozen agent-format summary line
    # depends on: an output-dir under the project renders the same short
    # relative path it always has.
    project_dir = Path("/repo")
    jsonl_path = project_dir / ".moonbuggy" / "results.jsonl"
    assert _display_path(jsonl_path, project_dir) == ".moonbuggy/results.jsonl"


def test_display_path_falls_back_to_the_absolute_path():
    # `--output-dir` may be given as an absolute path. `project_dir /
    # args.output_dir` then silently discards `project_dir` -- an absolute
    # right operand replaces the left one under `/` -- so `jsonl_path` ends up
    # outside `project_dir` and `relative_to` would raise. Criterion H5: an
    # anticipated shape of input must never produce a traceback, so this
    # degrades to the absolute path instead.
    project_dir = Path("/repo")
    jsonl_path = Path("/tmp/elsewhere/results.jsonl")
    assert _display_path(jsonl_path, project_dir) == "/tmp/elsewhere/results.jsonl"


def _cache_key(tmp_path, *argv):
    """The key one mutant gets under `argv`, through the CLI's own wiring."""
    args = _build_parser().parse_args(list(argv))
    cache, _ = _prepare_cache(args, tmp_path)
    assert cache is not None
    mutant = Mutant(
        id="lib.py:2:comparison_swap:0",
        module="lib.py",
        line=2,
        operator="comparison_swap",
        original="return stock > 0",
        mutated="return stock >= 0",
    )
    return cache.key_for(mutant, tmp_path, ("test_lib.py::test_x",))


def test_pytest_args_reach_the_cache_key(tmp_path):
    """The wiring, not the hashing -- `cache.py` proves the digest changes,
    this proves the CLI actually hands it the arguments. Without it, the two
    correct halves can still be connected by nothing."""
    bare = _cache_key(tmp_path, "--project", str(tmp_path))
    doctests = _cache_key(
        tmp_path, "--project", str(tmp_path), "--pytest-arg=--doctest-modules"
    )

    assert bare != doctests


def test_the_same_command_line_produces_the_same_cache_key(tmp_path):
    first = _cache_key(tmp_path, "--project", str(tmp_path), "--pytest-arg=-x")
    second = _cache_key(tmp_path, "--project", str(tmp_path), "--pytest-arg=-x")

    assert first == second


def _tiny_project(root):
    (root / "pytest.ini").write_text("[pytest]\n")
    (root / "lib.py").write_text("def one():\n    return 1\n")
    (root / "test_lib.py").write_text("def test_nothing():\n    assert True\n")
    return root


def test_since_outside_a_git_repository_exits_2(tmp_path, capsys):
    # Criterion H5: the flag needs git history, and saying so beats a
    # traceback out of subprocess.
    _tiny_project(tmp_path)

    code = main(["--project", str(tmp_path), "--since", "main"])

    assert code == 2
    assert "not inside a git repository" in capsys.readouterr().err


def test_since_with_an_unknown_ref_exits_2(tmp_path, capsys):
    _tiny_project(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)

    code = main(["--project", str(tmp_path), "--since", "no-such-branch"])

    assert code == 2
    err = capsys.readouterr().err
    assert "no-such-branch" in err
    assert "fetch-depth" in err


def test_since_does_not_enter_the_cache_fingerprint(tmp_path):
    # A mutant's verdict cannot depend on how the run reached it, so a
    # diff-scoped run must fill and read the same cache as a full one. If
    # `--since` were folded into the fingerprint, every PR run would start
    # cold and the flag's whole point -- being cheap -- would go with it.
    full = _cache_key(tmp_path, "--project", str(tmp_path))
    scoped = _cache_key(tmp_path, "--project", str(tmp_path), "--since", "origin/main")

    assert full == scoped


def _accepted_project(root):
    """A project with one survivor already recorded in `results.jsonl`.

    `moonbuggy accept` reads the last run's records rather than re-generating
    mutants, so a fixture for it is a results file, not a source tree.
    """
    _tiny_project(root)
    (root / ".moonbuggy").mkdir(exist_ok=True)
    (root / ".moonbuggy" / "results.jsonl").write_text(
        json.dumps(
            {
                "id": "lib.py:2:constant_int:0",
                "status": "SURVIVED",
                "file": "lib.py",
                "line": 2,
                "operator": "constant_int",
                "category": "constant_int",
                "nearest_test": None,
                "tests_run": 1,
                "duration": 0.1,
                "module_level": False,
                "suppressed": False,
                "logging_call": False,
                "original": "return 1",
                "mutated": "return 2",
                "diff": "- return 1\n+ return 2",
                "accepted": False,
                "accept_reason": None,
            },
            sort_keys=True,
        )
        + "\n"
    )
    return root


def test_accept_writes_an_entry_a_later_run_can_read(tmp_path, capsys):
    _accepted_project(tmp_path)

    code = main(
        [
            "accept",
            "--project",
            str(tmp_path),
            "lib.py:2:constant_int:0",
            "--reason",
            "the constant is overwritten before any read",
        ]
    )

    assert code == 0
    entries = load(tmp_path / ".moonbuggy" / "accepted.toml")
    assert [e.id for e in entries] == ["lib.py:2:constant_int:0"]
    assert entries[0].reason == "the constant is overwritten before any read"
    assert "accepted.toml" in capsys.readouterr().err


def test_accept_refuses_an_id_the_last_run_never_produced(tmp_path, capsys):
    _accepted_project(tmp_path)

    code = main(
        ["accept", "--project", str(tmp_path), "lib.py:99:constant_int:0", "-r", "why"]
    )

    assert code == 2
    assert "lib.py:99:constant_int:0" in capsys.readouterr().err
    assert not (tmp_path / ".moonbuggy" / "accepted.toml").exists()


def test_accept_without_a_reason_is_refused(tmp_path, capsys):
    # A reason is the whole content of an acceptance. Without one the entry is
    # a claim nobody can check, which is the failure mode the docs warn about
    # for suppression markers. Refused with a sentence rather than by
    # `required=True`, so the message can say why rather than "expected one
    # argument".
    _accepted_project(tmp_path)

    code = main(["accept", "--project", str(tmp_path), "lib.py:2:constant_int:0"])

    assert code == 2
    assert "--reason" in capsys.readouterr().err
    assert not (tmp_path / ".moonbuggy" / "accepted.toml").exists()


def test_accept_list_prints_one_line_per_entry(tmp_path, capsys):
    _accepted_project(tmp_path)
    main(["accept", "--project", str(tmp_path), "lib.py:2:constant_int:0", "-r", "why"])
    capsys.readouterr()

    code = main(["accept", "--project", str(tmp_path), "--list"])

    out = capsys.readouterr().out
    assert code == 0
    assert out.splitlines() == [
        "lib.py:2:constant_int:0  operator=constant_int  "
        "accepted_at=" + date.today().isoformat() + "  reason=why"
    ]


def test_accept_remove_takes_an_entry_back_out(tmp_path, capsys):
    _accepted_project(tmp_path)
    main(["accept", "--project", str(tmp_path), "lib.py:2:constant_int:0", "-r", "why"])

    code = main(
        ["accept", "--project", str(tmp_path), "--remove", "lib.py:2:constant_int:0"]
    )

    assert code == 0
    assert load(tmp_path / ".moonbuggy" / "accepted.toml") == ()


def test_accept_remove_says_so_when_there_is_nothing_to_remove(tmp_path, capsys):
    _accepted_project(tmp_path)

    code = main(["accept", "--project", str(tmp_path), "--remove", "lib.py:2:x:0"])

    assert code == 2
    assert "lib.py:2:x:0" in capsys.readouterr().err


def test_accept_warns_when_the_ledger_would_not_be_committed(tmp_path, capsys):
    # `.moonbuggy/` is a directory most projects ignore, moonbuggy's own repo
    # included. A ledger nobody can commit disappears on the next clone, and
    # the moment it is written is the only moment the warning is actionable.
    _accepted_project(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text(".moonbuggy/\n")

    main(["accept", "--project", str(tmp_path), "lib.py:2:constant_int:0", "-r", "why"])

    err = capsys.readouterr().err
    assert "git" in err and "ignore" in err


def test_a_broken_ledger_exits_2_rather_than_running(tmp_path, capsys):
    _accepted_project(tmp_path)
    (tmp_path / ".moonbuggy" / "accepted.toml").write_text("[[accepted]\n")

    code = main(["--project", str(tmp_path)])

    assert code == 2
    assert "accept file" in capsys.readouterr().err


def _help_text():
    """`moonbuggy -h`, as an agent reading it before its first run would see."""
    return _build_parser().format_help()


def test_help_explains_what_a_cache_hit_depends_on():
    """#13 made `-h` the advertised onboarding path, so anything an agent has
    to reason about before acting has to survive there. Cache invalidation was
    only discoverable by experiment: the flags were listed, what a hit depends
    on was not."""
    text = _help_text()

    assert "Caching" in text
    # The four halves of the key, in the words the user's own command line
    # uses -- a paragraph that says "the run's inputs" is not actionable.
    for phrase in ("module", "test file", "--pytest-arg", "--timeout"):
        assert phrase in text, phrase
    assert "--no-cache" in text


def test_help_explains_how_test_selection_picks_tests():
    """The other half: `tests_run` is the number an agent acts on, and nothing
    said where it comes from or what zero means."""
    text = _help_text()

    assert "Test selection" in text
    assert "tests_run=0" in text
    # As of #20 that case has its own status; help that still called it
    # SURVIVED would send an agent looking for a test that cannot exist.
    assert "NO_COVERAGE" in text


def test_help_does_not_claim_the_coverage_map_is_persisted():
    """moonbuggy has never written a line->test map to disk. Help that implied
    one would send an agent hunting for a file, and hunting for a stale-map
    explanation for a `tests_run` it did not expect."""
    text = _help_text()

    assert "rebuilt every run" in text
    assert "never written to disk" in text


def test_every_option_the_parser_accepts_carries_help_text():
    """`-h` is a promise as of #13, and a flag listed with a bare metavar and
    nothing beside it is the one shape of help that is worse than absent."""
    parsers = {"moonbuggy": _build_parser()}
    for action in _build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            parsers.update(
                {f"moonbuggy {name}": p for name, p in action.choices.items()}
            )

    undocumented = [
        f"{prog}: {action.dest}"
        for prog, parser in parsers.items()
        for action in parser._actions
        if not action.help and not isinstance(action, argparse._SubParsersAction)
    ]
    assert undocumented == []


def _subcommand_parser(name):
    """The parser behind `moonbuggy <name>`."""
    for action in _build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices[name]
    raise AssertionError("no subparsers on the root parser")


def _subcommand_help(name):
    """`moonbuggy <name> -h`, as argparse would render it."""
    return _subcommand_parser(name).format_help()


def test_help_enumerates_the_whole_status_vocabulary():
    """The two things an agent acts on are the status on a result line and the
    exit code, and neither was on the help surface: `KILLED` and
    `KILLED_BY_ERROR` appeared in `-h` zero times. Driven off STATUS_KEYWORDS
    rather than a hardcoded list, so an eighth status cannot ship undocumented.
    """
    text = _help_text()

    assert "Statuses:" in text
    for status in STATUS_KEYWORDS:
        assert status in text, status


def test_help_says_which_statuses_are_findings():
    """`finding` is the word the exit code, `--fail-on-unexplained` and the
    ledger are all defined in terms of, and it was defined nowhere."""
    text = _help_text()

    # The sentence that defines the word has to name both findings, and the
    # exit-code section has to name the four that are not: an agent that reads
    # TIMEOUT as a gate failure fails a build that passed.
    definition = [line for line in text.splitlines() if "*findings*" in line]
    assert definition, text
    for status in FINDING_STATUSES:
        assert status in definition[0], status

    exits = text.split("Exit codes:", 1)[1]
    for status in STATUS_KEYWORDS - set(FINDING_STATUSES) - {"KILLED"}:
        assert status in exits, status


def test_help_states_every_exit_code_main_can_return():
    """`-h` is the advertised onboarding path (#13) and a CI wrapper written
    from it has to know that 1 is a result rather than an error, and that 130
    exists at all."""
    text = _help_text()

    assert "Exit codes:" in text
    section = text.split("Exit codes:", 1)[1].split("\n\n\n")[0]
    for code in ("0", "1", "2", "130"):
        assert f"\n  {code}" in section, code
    assert "--fail-on-unexplained" in section


def test_help_does_not_read_tests_run_zero_as_a_biconditional():
    """SKIPPED mutants also carry tests_run=0. An agent filtering on it to find
    coverage gaps would mis-classify every suppressed mutant."""
    text = _help_text()

    selection = text.split("Test selection:", 1)[1]
    assert "SKIPPED" in selection
    assert "tests_run=0" in selection


def test_help_names_the_suppression_marker():
    """`# moonbuggy: skip` is the only way to silence one mutant, and the
    string did not occur anywhere in any `-h` output -- SKIPPED was presented
    as a logging-only status by `--include-logging-mutants`."""
    assert "# moonbuggy: skip" in _help_text()


def test_the_plus_prefix_is_not_described_as_adding_to_the_default_tier():
    """`+` adds to the rest of the selection, and only falls back to `default`
    when no bare token is named: `--operators deep,+boundary` resolves to the
    deep tier plus boundary, with none of the default tier in it."""
    text = _help_text()

    assert "adds to the default tier" not in text
    assert "deep,+boundary" in text


def test_the_operators_footer_example_is_not_already_in_the_default_tier(capsys):
    """A worked example naming a `default` member is a no-op that teaches the
    wrong model of `+`. `+boundary` was the example, and boundary is `default`.
    """
    _operators(argparse.Namespace(json=False))
    footer = capsys.readouterr().out.split("Select with --operators:", 1)[1]

    plussed = {
        word.strip("`.,")[1:]
        for word in footer.split()
        if word.strip("`.,").startswith("+")
    }
    assert plussed, footer
    assert not plussed & set(tier_members(DEFAULT_TIER))


def test_the_stdin_pipeline_run_teaches_matches_no_coverage_too():
    """`grep SURVIVED ... | moonbuggy run -` silently drops every NO_COVERAGE
    finding, which `run` handles and gates on identically. moonbuggy's own
    error message elsewhere in cli.py already prints the corrected form."""
    text = _subcommand_help("run")

    assert "NO_COVERAGE" in text
    assert "grep SURVIVED" not in text


def test_show_does_not_claim_its_output_dir_is_relative_to_the_project_root():
    """`show` is the one subcommand with no --project; it resolves --output-dir
    against the working directory."""
    show = _subcommand_parser("show")
    assert "project" not in {action.dest for action in show._actions}

    text = show.format_help()
    assert "current directory" in text
    assert "relative to the project root" not in text


def test_the_accept_file_help_does_not_contradict_its_own_default():
    """The default ledger path is `.moonbuggy/accepted.toml` and the default
    output dir is `.moonbuggy`, so "deliberately not under --output-dir" read
    as false two clauses after being given the default. The true claim is that
    --output-dir does not move it."""
    text = _help_text()

    assert "Deliberately not under --output-dir" not in text
    assert "--output-dir does not move it" in text


def test_the_reason_flag_is_not_described_as_unconditionally_required():
    """`accept --list` and `accept <id> --remove` both work without one."""
    text = _subcommand_help("accept")

    assert (
        "--list" in text.split("why this mutant is equivalent", 1)[1].split("\n\n")[0]
    )


def test_quiet_says_where_its_one_line_goes():
    """The summary line goes to stderr, so an agent capturing stdout for it
    gets an empty string."""
    text = _help_text()

    # The last occurrence: the first is in the usage line's flag list.
    quiet = text.rsplit("--quiet", 1)[1].split("--json")[0]
    assert "stderr" in quiet


def test_why_json_does_not_claim_the_results_record_shape():
    """It is JSONL, but its own record: no `status`, no `diff`. A `jq`
    filter written from the old wording matches nothing and says nothing."""
    text = _subcommand_help("why")

    assert "the same JSONL shape results.jsonl uses" not in text
    assert "status" in text.split("emit one JSON object per mutant", 1)[1]
