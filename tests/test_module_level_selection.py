"""Selection for module-level mutants narrows instead of widening to everything.

#128: a module-level constant such as ``_MAX_TAGS = 20`` -> ``21`` used to
select the whole suite, because the coverage map attributes import-time lines
to no test. On the reporter's ~13.9k-test suite every module-level mutant died
as a TIMEOUT inside the 30 s default, so the constants that matter most got no
verdict at all. The widen now goes to the tests that can observe the mutated
module, and only falls back to the whole suite when nothing observable exists.

These tests build :class:`~moonbuggy.coverage_pass.LineMap` objects directly --
no subprocess, no coverage pass -- so they run in the default (non-slow) suite.
"""

import pytest

from moonbuggy.coverage_pass import LineMap, _bound_names_at
from moonbuggy.mutant import Mutant


def build_linemap(root, lines, tests, files=None):
    """A LineMap from {module: {line: tests}} plus test files written to `root`.

    Keys are normalised the way `run_coverage_pass` records them: resolved
    against the project root.
    """
    mapping = {
        (str((root / module).resolve()), line): set(covering)
        for module, per_line in lines.items()
        for line, covering in per_line.items()
    }
    for relative, text in (files or {}).items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return LineMap(mapping, tests, root)


def module_level_mutant(module="pkg/constants.py", line=1, name_swap=True):
    """A module-level mutant shaped like the reporter's `_MAX_TAGS` case."""
    return Mutant(
        id="constants-L1-const",
        module=module,
        line=line,
        operator="constant_int",
        original="20",
        mutated="21" if name_swap else "19",
        module_level=True,
    )


def test_a_module_level_constant_selects_the_tests_that_name_it(tmp_path):
    # The reporter's shape: the constant's module is imported by both test
    # files, but only one mentions the constant. Selection must pick that one,
    # not the whole suite.
    linemap = build_linemap(
        tmp_path,
        {"pkg/constants.py": {}},  # import-time lines are in no context at all
        tests=["tests/test_tags.py::test_max", "tests/test_other.py::test_other"],
        files={
            "pkg/constants.py": "_MAX_TAGS = 20\n",
            "tests/test_tags.py": "from pkg.constants import _MAX_TAGS\n",
            "tests/test_other.py": "import pkg.constants\n",
        },
    )

    selected = linemap.select_for(module_level_mutant())

    assert selected == {"tests/test_tags.py::test_max"}


def test_selection_unions_the_tests_that_execute_the_module(tmp_path):
    # A test can kill a module-level mutant without naming the constant -- it
    # may observe a structure derived from it. Every test the map saw execute
    # any line of the mutated module belongs in the selection.
    linemap = build_linemap(
        tmp_path,
        {"pkg/constants.py": {10: ["tests/test_tags.py::test_max"]}},
        tests=["tests/test_tags.py::test_max", "tests/test_other.py::test_other"],
        files={
            "pkg/constants.py": "_MAX_TAGS = 20\n\n\ndef tag_count():\n    return 10\n",
            "tests/test_other.py": "import pkg\n",
        },
    )

    selected = linemap.select_for(module_level_mutant())

    assert selected == {"tests/test_tags.py::test_max"}


def test_selection_falls_back_to_the_whole_suite_when_nothing_observes(tmp_path):
    # The safety net: an empty selection would report a false NO_COVERAGE, a
    # claim about the user's suite that is really about ours. When neither the
    # map nor any name reference reaches the module, widen to everything.
    linemap = build_linemap(
        tmp_path,
        {"pkg/constants.py": {}},
        tests=["tests/test_other.py::test_other"],
        files={
            "pkg/constants.py": "import helper\n",  # binds `helper`; nobody says it
            "tests/test_other.py": "def test_other():\n    assert True\n",
        },
    )

    selected = linemap.select_for(module_level_mutant())

    assert selected == {"tests/test_other.py::test_other"}


def test_a_statement_that_binds_nothing_widens_only_to_module_touchers(tmp_path):
    # A decorator line binds no name, so the name scan contributes nothing and
    # selection is exactly the tests the map saw execute the module.
    linemap = build_linemap(
        tmp_path,
        {"pkg/deco.py": {5: ["tests/test_deco.py::test_scaled"]}},
        tests=["tests/test_deco.py::test_scaled", "tests/test_far.py::test_far"],
        files={
            "pkg/deco.py": (
                "import functools\n\n\n@functools.wraps(None)\ndef f():\n    pass\n"
            ),
            "tests/test_far.py": "import pkg\n",
        },
    )

    selected = linemap.select_for(module_level_mutant(module="pkg/deco.py", line=4))

    assert selected == {"tests/test_deco.py::test_scaled"}


@pytest.mark.parametrize(
    ("source", "line", "expected"),
    [
        ("_MAX_TAGS = 20\n", 1, {"_MAX_TAGS"}),
        ("_MAX_TAGS: int = 20\n", 1, {"_MAX_TAGS"}),
        ("_MAX_TAGS += 1\n", 1, {"_MAX_TAGS"}),
        ("LIMIT, OTHER = 3, 4\n", 1, {"LIMIT", "OTHER"}),
        ("for _i in range(3):\n    pass\n", 1, {"_i"}),
        ("from os import path as osp\n", 1, {"osp"}),
        ("import os.path\n", 1, {"os"}),
        ("class Grid:\n    pass\n", 1, {"Grid"}),
        ("def scaled(value, factor=2):\n    return value * factor\n", 1, {"scaled"}),
        ("X = 1\nY = 2\n", 2, {"Y"}),
        ("X = 1\n", 5, set()),
        ("def f(:\n", 1, set()),  # does not parse; over-widening is the safe error
    ],
)
def test_bound_names_at_recognises_the_shapes_of_module_level_binding(
    source, line, expected
):
    assert _bound_names_at(source, line) == expected
