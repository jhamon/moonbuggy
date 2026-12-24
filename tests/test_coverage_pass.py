"""Criterion D1: the line -> covering-tests map.

Built by pytest-cov's per-test contexts (see docs/development/spike-b-findings.md
for why that mechanism won). The tests here lean on cases where a wrong map causes
a false SURVIVED rather than merely a slow run, because those are the ones with
no external symptom.
"""

import os
import sys
from pathlib import Path

import pytest

from moonbuggy import coverage_pass, forkserver
from moonbuggy.coverage_pass import run_baseline_pass, run_coverage_pass
from moonbuggy.runner import run_session

FIXTURE = Path(__file__).parent / "fixtures" / "sample_project"

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def linemap():
    return run_coverage_pass(FIXTURE, FIXTURE / "sample")


def test_maps_a_line_to_the_test_that_executes_it(linemap):
    covering = linemap.tests_covering("sample/discounts.py", 11)

    assert "tests/test_discounts.py::test_small_order_not_bulk" in covering


def test_finds_covering_tests_in_a_differently_named_file(linemap):
    # The cross-file case. A tool selecting tests by module name would miss
    # test_pricing.py entirely and report discounts-L11-cmp as SURVIVED.
    covering = linemap.tests_covering("sample/discounts.py", 11)

    assert "tests/test_pricing.py::test_threshold_exactly_qualifies" in covering


def test_selects_fewer_tests_than_the_whole_suite(linemap):
    # Criterion D2. The entire point: a mutant on this line runs a subset.
    covering = linemap.tests_covering("sample/discounts.py", 16)

    assert 0 < len(covering) < len(linemap.all_tests())


def test_uncovered_line_maps_to_no_tests(linemap):
    # inventory-L15-const. restock_amount's early return is never reached, so
    # the map must be empty here -- and the runner must report SURVIVED without
    # running anything, rather than falling back to the whole suite.
    assert linemap.tests_covering("sample/inventory.py", 15) == set()


def test_all_tests_lists_the_whole_suite(linemap):
    assert len(linemap.all_tests()) == 23


def test_node_ids_are_usable_as_pytest_arguments(linemap):
    # pytest-cov records contexts as `<nodeid>|<phase>`; the phase suffix has to
    # be stripped or the id cannot be handed back to pytest to select with.
    for test_id in linemap.all_tests():
        assert "|" not in test_id
        assert "::" in test_id


def test_setup_and_teardown_phases_are_merged(linemap):
    # A line executed in a fixture belongs to the tests using that fixture.
    # Keeping only the `run` phase would drop those, select too few tests, and
    # produce false SURVIVEDs -- so all phases are unioned deliberately.
    covering = linemap.tests_covering("sample/discounts.py", 11)

    assert covering


# Every test that executes sample/discounts.py line 11, spelled out rather than
# counted: a map holding only the first of them is the failure under test.
LINE_11_TESTS = {
    "tests/test_discounts.py::test_large_order_is_bulk",
    "tests/test_discounts.py::test_no_discount_for_small_order",
    "tests/test_discounts.py::test_small_order_not_bulk",
    "tests/test_pricing.py::test_bulk_discount_is_twenty_percent",
    "tests/test_pricing.py::test_threshold_exactly_qualifies",
}


@pytest.fixture
def clean_coverage_env(monkeypatch):
    # The bug is what coverage picks when the caller says nothing, so the
    # caller must say nothing. setenv-then-delenv enrols each variable with
    # monkeypatch, so whatever a test or the code under test leaves behind is
    # rolled back at teardown. That is bookkeeping for COVERAGE_FILE, which
    # run_session assigns in this process, and for tests that set an explicit
    # core. It is NOT how COVERAGE_CORE leaks are handled: the tests below assert
    # on os.environ themselves, before teardown.
    for name in ("COVERAGE_CORE", "COVERAGE_FILE"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


def _coverage_pass(monkeypatch):
    return run_coverage_pass(FIXTURE, FIXTURE / "sample")


def _coverage_pass_subprocess(monkeypatch):
    return run_coverage_pass(FIXTURE, FIXTURE / "sample", use_fork=False)


def _baseline_pass(monkeypatch):
    return run_baseline_pass(FIXTURE, FIXTURE / "sample")[0]


def _baseline_pass_subprocess(monkeypatch):
    monkeypatch.setattr(forkserver, "available", lambda: False)
    return run_baseline_pass(FIXTURE, FIXTURE / "sample")[0]


def _warm_session(monkeypatch):
    # No mutants: the coverage run inside the warm host is what is under test.
    return run_session(FIXTURE, [], FIXTURE / "sample", jobs=1, probes=0)[0]


COVERAGE_ENTRY_POINTS = [
    _coverage_pass,
    _coverage_pass_subprocess,
    _baseline_pass,
    _baseline_pass_subprocess,
    _warm_session,
]


@pytest.mark.parametrize("build_map", COVERAGE_ENTRY_POINTS)
def test_unset_core_still_records_every_covering_test(
    clean_coverage_env, monkeypatch, build_map
):
    linemap = build_map(monkeypatch)

    # On CPython 3.14 coverage's default sysmon core keeps only the first test
    # to run a line, so without a fix this set has a single member.
    assert linemap.tests_covering("sample/discounts.py", 11) == LINE_11_TESTS
    assert len(linemap.all_tests()) == 23
    # The core is chosen for the child only; this process's choice is unchanged.
    assert "COVERAGE_CORE" not in os.environ


@pytest.mark.parametrize("build_map", COVERAGE_ENTRY_POINTS)
def test_explicit_core_is_left_alone_and_still_records_every_covering_test(
    clean_coverage_env, monkeypatch, build_map
):
    monkeypatch.setenv("COVERAGE_CORE", "pytrace")

    linemap = build_map(monkeypatch)

    assert os.environ["COVERAGE_CORE"] == "pytrace"
    assert linemap.tests_covering("sample/discounts.py", 11) == LINE_11_TESTS
    assert len(linemap.all_tests()) == 23


def test_core_env_forces_ctrace_only_where_sysmon_is_the_default(clean_coverage_env):
    expected = {"COVERAGE_CORE": "ctrace"} if sys.version_info >= (3, 14) else {}

    assert coverage_pass.coverage_core_env() == expected
    assert "COVERAGE_CORE" not in os.environ


@pytest.mark.parametrize("core", ["ctrace", "pytrace", "sysmon"])
def test_core_env_defers_to_an_explicit_core(clean_coverage_env, monkeypatch, core):
    monkeypatch.setenv("COVERAGE_CORE", core)

    assert coverage_pass.coverage_core_env() == {}
