"""``--dir`` moves the WHOLE harness to another test tree, not just a glob.

The test tree was hard-wired to ``<repo>/tests`` in four places that have to
agree: the CMake module globs its kinds from ``${TESTS}``, the driver spells
the tree into the configure, ``edd.runner`` resolves every kind's directory
from ``TEST_DIR``, and the build dir is named from it.  A flag that moved
only some of them would run one tree's tests against another tree's sources —
which is why these tests ask the CLI (the one entry that has to move them all)
rather than reading any single file.

The fixture below is a tree with ONE test of EVERY kind, built in ``tmp_path``
so it shares neither a name nor a file with the repository's own tree.  What
the tests then assert is that the alternative root's own tests are discovered,
with their kinds, and that nothing from ``tests/`` leaks in alongside them.

The last two are the two halves of "two trees must not be confused with one":
each tree gets its own build dir, and a path that names no tree is refused
rather than quietly discovering nothing (a run that finds 0 tests and exits 0
is the one verdict a harness must never produce for a mistyped path).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TEST_PY = REPO / 'scripts_v2' / 'test.py'

# One test per layout directory discovery knows about.  Each file is what
# makes its kind a kind: a ``.f`` in e2e_single/, a ``CHECK`` source in
# codegen_check/, an ``f2c_check.txt``-bearing directory in
# codegen_check_multi/, a **directory with a CMakeLists** (the directory NAME
# is the test) in e2e_multi/, a gen.py+check.py pair in e2e_gen/, a
# ``test_*.py`` in unit/ and a ``.cpp`` probe in runtime/.
_FIXTURE = {
    'e2e_single/alt_only_case.f':
        '      PROGRAM ALT_ONLY\n      WRITE(*,*) 1\n      END\n',
    'codegen_check/alt_check.f':
        'C CODEGEN_CHECK\n      PROGRAM ALT_CHECK\n      END\n',
    'codegen_check_multi/alt_multi_check/a.f':
        '      SUBROUTINE ALT_MULTI_CHECK\n      END\n',
    'codegen_check_multi/alt_multi_check/f2c_check.txt': 'a.f\n',
    'e2e_multi/alt_multi/CMakeLists.txt':
        '# minimal e2e_multi directory: the API call IS the kind marker\n'
        'alforce_add_convert(alt_multi a.f)\n',
    'e2e_multi/alt_multi/a.f':
        '      PROGRAM ALT_MULTI\n      END\n',
    'e2e_gen/alt_gen/gen.py':
        "import sys\nopen(sys.argv[sys.argv.index('-o') + 1], 'w').write('')\n",
    'e2e_gen/alt_gen/check.py': 'raise SystemExit(0)\n',
    'unit/test_alt_unit.py': 'def test_alt_unit():\n    assert True\n',
    'runtime/alt_probe.cpp': 'int main() { return 0; }\n',
}

# What the CLI must report for that tree: every kind, named the way discovery
# names it (an e2e_multi/e2e_gen test IS its directory, a unit test keeps its
# ``test_`` prefix).
_EXPECTED = {
    'alt_only_case': 'e2e_single',
    'alt_check': 'codegen_check',
    'alt_multi_check': 'codegen_check',
    'alt_multi': 'e2e_multi',
    'alt_gen': 'e2e_gen',
    'test_alt_unit': 'unit',
    'alt_probe': 'runtime',
}


@pytest.fixture
def alt_tree(tmp_path: Path) -> Path:
    """A complete test tree of its own, outside the repository."""
    for rel, text in _FIXTURE.items():
        p = tmp_path / 'alt_tests' / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp_path / 'alt_tests'


def _list(*args: str) -> tuple[int, str]:
    """Run the real CLI's ``list``, returning (exit code, stdout).

    Through a subprocess on purpose: the flag has to work for the entry point
    a user types, not only for an imported function.
    """
    r = subprocess.run([sys.executable, str(TEST_PY), 'list', *args],
                       capture_output=True, text=True, cwd=str(REPO))
    return r.returncode, r.stdout


def _kinds(*args: str) -> dict[str, str]:
    """``list``'s output as ``{name: kind}`` (its own ``name [kind]`` format).

    A line only counts when its tag is one of the runner's kinds: ``list``
    shares stdout with the logger, so a status line (the run announcing which
    tree it walked) must not be read as a test.
    """
    from edd import runner

    code, out = _list(*args)
    assert code == 0, out
    out_kinds: dict[str, str] = {}
    for line in out.splitlines():
        name, _, tag = line.rpartition(' [')
        kind = tag.rstrip(']')
        if kind in runner.ALL_KINDS and name and not name.startswith('['):
            out_kinds[name.strip()] = kind
    return out_kinds


def test_the_flag_discovers_every_kind_under_the_other_tree(alt_tree):
    """Every kind comes from --dir's tree, and only from it.

    The equality is the load-bearing part: a tree with one test of each kind
    would also satisfy a "contains" check if discovery had quietly kept the
    repository's ~2000 tests alongside them.
    """
    assert _kinds('--dir', str(alt_tree)) == _EXPECTED


def test_a_tree_that_carries_only_some_kinds_is_still_a_tree(tmp_path):
    """A tree need not hold all seven directories to be runnable.

    ``--dir`` may point at a tree carrying only the kind being worked on.
    Discovery must read a missing kind directory as "no tests of that kind"
    — an unguarded listing of it is a traceback that loses the whole run
    (measured on a tree with no unit/), not an empty kind.
    """
    (tmp_path / 'e2e_single').mkdir()
    (tmp_path / 'e2e_single' / 'alt_lonely.f').write_text(
        '      PROGRAM ALT_LONELY\n      END\n')

    assert _kinds('--dir', str(tmp_path)) == {'alt_lonely': 'e2e_single'}


def test_a_repository_test_does_not_leak_into_the_other_tree(alt_tree):
    """The control: a name that only ``<repo>/tests`` has must NOT appear.

    Read out of the default listing rather than hard-coded, so renaming a test
    in tests/ cannot make this pass for the wrong reason.
    """
    default = _kinds()
    repo_single = [n for n, k in default.items() if k == 'e2e_single']
    assert repo_single, 'the default tree must discover e2e_single tests'

    under_alt = _kinds('--dir', str(alt_tree))

    assert repo_single[0] not in under_alt
    assert set(under_alt) == set(_EXPECTED)


def test_without_the_flag_the_repository_tree_is_used():
    """No flag is the tree it always was: ``<repo>/tests``.

    The name asserted is a file that EXISTS under tests/e2e_single, so this
    cannot pass on a tree that lost its tests.
    """
    on_disk = {p.stem for p in (REPO / 'tests' / 'e2e_single').glob('*.f')}
    assert on_disk, 'the repository tree has no e2e_single .f files'

    assert on_disk <= set(_kinds())


def test_a_different_tree_gets_its_own_build_dir(alt_tree, tmp_path):
    """Two trees must not share one build dir — nor one name for the default.

    A shared build dir is not a slow run, it is a wrong one: the C++ built
    from one tree's sources would be judged as the other tree's test.  The
    default keeps the historical name (so a no-flag run is untouched), and
    every other tree gets a suffix derived from its resolved path.
    """
    from flow import run as flow_run

    default = flow_run.build_dir('gfortran', False)
    assert default.name == 'build_test_v2_i4_gfortran'
    assert default.parent == REPO

    alt = flow_run.build_dir('gfortran', False, alt_tree)
    other = flow_run.build_dir('gfortran', False, tmp_path / 'another_tree')

    assert alt.name.startswith('build_test_v2_i4_gfortran_')
    assert alt != default
    assert alt != other


def test_two_spellings_of_one_tree_are_one_build_dir(alt_tree):
    """``--dir`` resolves the path, so one tree cannot become two builds."""
    from flow import run as flow_run

    spelled = Path(str(alt_tree) + '/./')

    assert flow_run.build_dir('gfortran', False, spelled) == \
        flow_run.build_dir('gfortran', False, alt_tree)


def test_a_path_that_names_no_tree_is_refused(tmp_path):
    """A mistyped root must fail loudly, not discover nothing.

    Discovery over a missing directory yields no tests, and a run of no tests
    exits 0 — so without this guard a typo reports success.
    """
    code, out = _list('--dir', str(tmp_path / 'no_such_tree'))

    assert code != 0
    assert 'not a directory' in out
