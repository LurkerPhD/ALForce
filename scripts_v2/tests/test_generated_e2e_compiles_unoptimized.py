"""A generated e2e test's C++ target must compile unoptimized.

`alforce_add_generated` exists for tests whose fixture is generated rather than
checked in, and those are judged by a checker of their own -- correctness, cell
by cell, nothing that measures speed.  Their translation unit is the biggest in
the suite by construction: fmtmatrix multiplies its two authorities into 20120
cases, and its 2.3 MB unit is what takes cc1plus past 2 GB, times the configs
building at once.  Optimizing it buys nothing and costs both memory and wall
clock, measured on the real unit:

    -O0  2.60 GB   37 s
    -O3  3.57 GB  254 s

So the generated target compiles at -O0.

WHY THIS TEST ASKS CMAKE RATHER THAN READING THE FRAMEWORK.  The first attempt
at this shipped a `if(TARGET f2c_${NAME}_gen) target_compile_options(... -O0)`
inside `alforce_add_single` -- and had no effect at all, because
`alforce_add_generated` does not call `alforce_add_single`: it creates its own
targets.  The guard tested for a target that is never present in that function,
so the source read as correct while the flag reached nothing.  A test that
greps the .cmake file would have passed on that.  This one asks CMake for the
command it would run, which is the only place the decision is visible.

The plain-target case is the control: if someone later forces -O0 across the
suite, ordinary e2e tests -- whose timing is the point -- must not silently
lose their optimization.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

PROJECT = """\
cmake_minimum_required(VERSION 3.16)
project(mini_probe LANGUAGES C CXX Fortran)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
include("{repo}/tests/cmake/alforce_test.cmake")
alforce_setup()
enable_testing()
alforce_add_single(mini_single "${{CMAKE_CURRENT_SOURCE_DIR}}/src/mini_single.f90")
alforce_add_generated(mini_gen "${{CMAKE_CURRENT_SOURCE_DIR}}/genmini/gen.py"
                                "${{CMAKE_CURRENT_SOURCE_DIR}}/genmini/check.py")
"""

# The generator/checker are never run (this test only configures), but both
# paths must exist for alforce_add_generated to accept the test.
GENERATOR = "import sys\nopen(sys.argv[sys.argv.index('-o') + 1], 'w').write('')\n"
CHECKER = "raise SystemExit(0)\n"


def _opt_flags(build_dir: Path, target: str) -> list[str]:
    """The -O flags CMake would give ``target``'s .cpp, in command order.

    `ninja -t commands` prints what it WILL run, so this reads the real
    decision without compiling anything.
    """
    out = subprocess.run(['ninja', '-t', 'commands', target],
                         cwd=build_dir, capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr
    for line in out.stdout.splitlines():
        if '.cpp.o' in line and ' -c ' in line:
            return [tok for tok in line.split() if tok.startswith('-O')]
    raise AssertionError(f'no C++ compile command for {target}:\n{out.stdout}')


@pytest.fixture(scope='module')
def configured():
    """A tiny project using both add paths, configured in Release.

    It lives under the repo root on purpose: ``alforce_setup`` derives the
    project root from the source dir's parent, so a scratch dir in /tmp would
    point the pipeline at the wrong tree.  The ``build_`` prefix keeps it out
    of git (see .gitignore).
    """
    root = REPO / 'build_unit_mini_cmake_probe'
    shutil.rmtree(root, ignore_errors=True)
    try:
        (root / 'src').mkdir(parents=True)
        (root / 'genmini').mkdir()
        (root / 'CMakeLists.txt').write_text(PROJECT.format(repo=REPO))
        (root / 'src' / 'mini_single.f90').write_text(
            '      PROGRAM MINI\n      WRITE(*,*) 1\n      END\n')
        (root / 'genmini' / 'gen.py').write_text(GENERATOR)
        (root / 'genmini' / 'check.py').write_text(CHECKER)

        build = root / '_b'
        r = subprocess.run(['cmake', '-G', 'Ninja', '-S', str(root),
                            '-B', str(build), '-DCMAKE_BUILD_TYPE=Release'],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
        yield build
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a_generated_target_compiles_at_O0(configured):
    flags = _opt_flags(configured, 'f2c_mini_gen_cpp')
    assert flags and flags[-1] == '-O0', (
        f'a generated test must compile unoptimized (last -O wins), got {flags}')


def test_a_plain_target_keeps_its_optimization(configured):
    flags = _opt_flags(configured, 'f2c_mini_single_cpp')
    assert '-O0' not in flags, (
        f'only GENERATED tests compile unoptimized; an ordinary e2e test\'s '
        f'timing is the point, got {flags}')
    assert any(f.startswith('-O') and f != '-O0' for f in flags), (
        f'a Release configure must optimize the plain target, got {flags}')
