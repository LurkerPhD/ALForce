"""Discriminating variant: the nested-cache sweep may not hardcode a shape.

Companion to ``test_gap_lapack_stale_cmake_cache_3.py``, which reproduces the
real defect over LAPACK's own ``CMAKE/CheckTimeFunction.cmake`` shape: one
nested CMake project at ``<build_dir>/INSTALL`` whose source dir comes from the
source tree.  That reproduction admits a *proxy* repair — teach the sweep the
LAPACK shape instead of the rule:

  * sweep ``<build_dir>/INSTALL/CMakeCache.txt`` by name, or
  * sweep one level (``<build_dir>/*/CMakeCache.txt``), or
  * sweep only caches whose path mentions ``INSTALL``,

and test 3 goes green.  Every one of those dies here, because nothing about
"which caches a configure cannot reuse" is a name or a depth: it is
``CMAKE_HOME_DIRECTORY`` versus the directory being configured.  A project may
nest a ``try_compile``'s binary dir at any depth and call it anything — LAPACK
puts one at ``INSTALL`` (1 level), CMake's own ``FortranCInterface`` module puts
one at ``CMakeFiles/FortranCInterface/VerifyC`` (3 levels).

This corpus therefore nests two probes, neither of them LAPACK-shaped:

    PROBE        → <build_dir>/PROBE                (1 level, arbitrary name)
    TIMING/VERIFY→ <build_dir>/TIMING/VERIFY        (2 levels)

Both take their SOURCE dir from the source tree, so after a pure-Fortran
baseline both caches pin the corpus — and in the mixed build both are foreign
to the overlay.  A depth-1 sweep clears ``PROBE`` and misses ``TIMING/VERIFY``;
a name-keyed sweep misses both.  Either way the missed one aborts its own
configure (``does not match the source ... used to generate cache``), which
takes the parent configure down with it, and the stem never compiles.

Not a vacuous pass.  Step 0 pins the nested Fortran as correct and running.
Step 1 asserts the baseline really left BOTH nested caches rooted at the corpus
(so step 2 collides for the right reason, and at both depths).  Step 2 asserts
the mixed build is green, quotes no cache-identity error, compiled the stem
from its ``.cpp``, and re-rooted both probes at the tree it configured — the
evidence the nested configures ran against the overlay rather than being
skipped or the probes having been dropped.

Fix-agnostic within the honest rule: re-rooting a foreign cache, wiping it,
or wiping its probe directory all go green together.  What fails is anything
that decides "foreign" from a name or a depth.

The second test pins the same rule one layer down — on ``src/cmake_build.py``
itself, over caches that never reach a compiler.  The build-level case above is
what kills a proxy; this one holds the edges a build cannot stage: a cache that
records no source dir at all, a cache the sweep has no business reading, and
the report order a caller logs.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

BUILDER = ROOT / '.github' / 'skills' / 'lapack-build' / 'scripts'
sys.path.insert(0, str(BUILDER))

from src.cmake_build import cache_home_dir  # noqa: E402

import build_lapack  # noqa: E402

FFLAGS = '-O2 -fno-automatic'
CXXFLAGS = '-O2'

# The probes, as (subdir relative to the tree root, probe name).  The names and
# the depths are deliberately NOT LAPACK's: a sweep that knows the LAPACK shape
# must not pass this case.
_PROBES = (
    ('PROBE', 'PROBE_ALT'),
    ('TIMING/VERIFY', 'PROBE_DEEP'),
)

# One macro, called once per probe — the shape LAPACK's CheckTimeFunction.cmake
# uses (``try_compile(RES ${PROJECT_BINARY_DIR}/DIR ${PROJECT_SOURCE_DIR}/DIR)``),
# with the directory parameterised so the depth and the name can vary.
_CHECK_NESTED_PROBES_CMAKE = """\
macro(CHECK_NESTED_PROBE SUBDIR FUNCTION VARIABLE)
  try_compile(RES
    ${PROJECT_BINARY_DIR}/${SUBDIR}
    ${PROJECT_SOURCE_DIR}/${SUBDIR}
    TIMING secondtst_${FUNCTION}
    CMAKE_FLAGS
      -DCMAKE_VERBOSE_MAKEFILE=ON
    OUTPUT_VARIABLE OUTPUT)
  if(RES)
    set(${VARIABLE} ${FUNCTION} CACHE INTERNAL "Have Fortran function ${FUNCTION}")
    message(STATUS "Looking for Fortran ${FUNCTION} - found")
  else()
    message(STATUS "Looking for Fortran ${FUNCTION} - not found")
  endif()
endmacro()
"""


def _make_corpus(tmp_path: Path) -> Path:
    """A miniature corpus with two nested try_compile projects.

    LAPACK-shaped in every respect that matters — a library in ``SRC`` and
    probes whose build dir is nested under the build dir while their source dir
    comes from the source tree — except the probes' names and depths.
    """
    corpus = tmp_path / 'corpus'
    (corpus / 'SRC').mkdir(parents=True)
    (corpus / 'CMAKE').mkdir(parents=True)
    (corpus / 'CMAKE' / 'CheckNestedProbes.cmake').write_text(
        _CHECK_NESTED_PROBES_CMAKE)
    (corpus / 'CMakeLists.txt').write_text(
        'cmake_minimum_required(VERSION 3.18)\n'
        'project(minilap C Fortran)\n'
        'set(CMAKE_MODULE_PATH "${PROJECT_SOURCE_DIR}/CMAKE" '
        '${CMAKE_MODULE_PATH})\n'
        'include(CheckNestedProbes)\n'
        'set(PROBE_ALT NONE)\n'
        'set(PROBE_DEEP NONE)\n'
        'CHECK_NESTED_PROBE(PROBE PROBE_ALT PROBE_ALT)\n'
        'CHECK_NESTED_PROBE(TIMING/VERIFY PROBE_DEEP PROBE_DEEP)\n'
        'add_subdirectory(SRC)\n')
    for subdir, name in _PROBES:
        (corpus / subdir).mkdir(parents=True)
        # Free of intrinsics on purpose: the case isolates the cache identity,
        # so it must not also depend on a compiler's ETIME.
        (corpus / subdir / 'CMakeLists.txt').write_text(
            f'cmake_minimum_required(VERSION 3.18)\n'
            f'project({name} Fortran)\n'
            f'add_executable(secondtst_{name} second_{name}.f '
            f'secondtst_{name}.f)\n')
        (corpus / subdir / f'second_{name}.f').write_text(
            '      DOUBLE PRECISION FUNCTION SECOND()\n'
            '      SECOND = 0.0D0\n'
            '      END\n')
        (corpus / subdir / f'secondtst_{name}.f').write_text(
            f'      PROGRAM {name}TST\n'
            "      PRINT *, 'SELF-CHECK OK'\n"
            '      END\n')
    (corpus / 'SRC' / 'CMakeLists.txt').write_text(
        'add_library(minilap STATIC foo.f)\n')
    (corpus / 'SRC' / 'foo.f').write_text(
        '      SUBROUTINE FOO\n'
        '      END\n')
    return corpus


def _make_candidates(tmp_path: Path) -> Path:
    """The conversion output for the one stem this case converts."""
    cand = tmp_path / 'cpp_candidates'
    (cand / 'SRC').mkdir(parents=True)
    (cand / 'SRC' / 'foo.cpp').write_text(
        '// deepf2c output for SRC/foo.f\n'
        'extern "C" {\n'
        'void foo_() {}\n'
        '}\n')
    (cand / 'SRC' / 'foo.h').write_text('// header for SRC/foo.f\n')
    return cand


def _cache_home(cache: Path) -> Path:
    """The source dir a CMake cache was generated from.

    The module's own reader, not a private copy: a test that re-implements the
    parser it is testing keeps passing against its own regex when the real one
    changes.
    """
    home = cache_home_dir(cache)
    assert home is not None, f'{cache} has no CMAKE_HOME_DIRECTORY to reuse'
    return home


# ── the rule itself, on caches that never reach a compiler ────────────────
#
# The builders sweep through ``src/cmake_build.py``; these pin what that module
# decides, including the states a real configure cannot be made to produce.

def _synthetic_cache(path: Path, home: str | None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = '' if home is None else f'CMAKE_HOME_DIRECTORY:INTERNAL={home}\n'
    path.write_text(f'# generated\n{entry}CMAKE_BUILD_TYPE:STRING=Release\n')
    return path


def test_the_rule_is_the_configured_directory_itself(tmp_path):
    """A cache reused only when its root IS the directory being configured.

    ``home`` below ``src_dir`` is NOT reusable: that is ``cmake -S <tree>/sub``
    then ``cmake -S <tree>`` into one build dir — the same refusal, told by the
    rule that no cache is foreign.  A nested project's own cache names its own
    root anyway, and the configure that owns the tree re-derives it.
    """
    from src.cmake_build import is_foreign_cache
    tree = tmp_path / 'tree'
    assert not is_foreign_cache(tree, tree)
    assert is_foreign_cache(tree / 'INSTALL', tree)
    assert is_foreign_cache(tree, tree / 'src_overlay')          # enclosing tree
    assert is_foreign_cache(tmp_path / 'elsewhere', tree)        # another corpus
    assert is_foreign_cache(tmp_path / 'cmake' / 'Verify', tree)  # CMake's module


def test_a_blank_recorded_root_is_no_root(tmp_path):
    """``Path('')`` is the process CWD — a delete/keep decision must not turn on
    where the sweep was launched from."""
    from src.cmake_build import cache_home_dir
    for value in ('   ', '\t'):
        cache = tmp_path / 'CMakeCache.txt'
        cache.write_text(f'CMAKE_HOME_DIRECTORY:INTERNAL={value}\n')
        assert cache_home_dir(cache) is None
    cache = tmp_path / 'CMakeCache.txt'
    cache.write_text('CMAKE_HOME_DIRECTORY:INTERNAL=\n')
    assert cache_home_dir(cache) is None


def test_the_sweep_clears_a_foreign_cache_and_its_state(tmp_path):
    from src.cmake_build import discard_foreign_caches
    build = tmp_path / 'build'
    cache = _synthetic_cache(build / 'CMakeCache.txt', '/other/corpus')
    (build / 'CMakeFiles').mkdir()
    (build / 'CMakeFiles' / 'stamp').write_text('x')

    found = discard_foreign_caches(tmp_path / 'overlay', build)

    assert [f.cache for f in found] == [cache]
    assert not cache.exists() and not (build / 'CMakeFiles').exists()


def test_a_foreign_nested_cache_is_cleared_beside_a_matching_top_one(tmp_path):
    """The poisoned state a real aborted configure leaves behind.

    Observed on ``build_lapack/curr``: a mixed configure that aborted on the
    nested probe re-rooted the TOP cache at the overlay while leaving the
    probe's at the corpus, so the two disagree.  A sweep that lets the
    top-level cache decide the whole subtree sees "this build dir is mine" and
    returns nothing — leaving exactly the cache whose stale root takes the next
    configure down.  Each cache is judged on its own root.
    """
    from src.cmake_build import discard_foreign_caches
    build = tmp_path / 'build'
    top = _synthetic_cache(build / 'CMakeCache.txt', str(tmp_path / 'overlay'))
    stale = _synthetic_cache(build / 'INSTALL' / 'CMakeCache.txt',
                             '/old/corpus/INSTALL')

    found = discard_foreign_caches(tmp_path / 'overlay', build)

    assert [f.cache for f in found] == [stale]
    assert not stale.exists()
    assert top.is_file(), 'the tree\'s own cache must survive — it is the ' \
                          'incremental state of every build after the first'


def test_the_sweep_reports_shallowest_first(tmp_path):
    """Callers log what was found; the top-level cache is the one that names the
    tree this build dir used to belong to (sorted by depth, not by spelling)."""
    from src.cmake_build import discard_foreign_caches
    build = tmp_path / 'build'
    top = _synthetic_cache(build / 'CMakeCache.txt', '/old/corpus')
    nested = _synthetic_cache(build / 'AAA' / 'CMakeCache.txt', '/old/corpus/AAA')
    assert [f.cache for f in discard_foreign_caches(tmp_path / 'overlay', build)] \
        == [top, nested]


def test_a_root_that_is_not_a_path_is_no_root(tmp_path):
    """A truncated cache can carry a NUL; ``resolve()`` would raise ValueError
    out of a sweep that only expects filesystem errors."""
    from src.cmake_build import cache_home_dir
    cache = tmp_path / 'CMakeCache.txt'
    cache.write_text('CMAKE_HOME_DIRECTORY:INTERNAL=/old/cor\x00pus\n')
    assert cache_home_dir(cache) is None


def test_the_sweep_reports_only_what_it_removed(tmp_path):
    """A cache a parent's ``CMakeFiles`` sweep already took is not reported as
    removed by this one — the caller logs the list as what it discarded."""
    from src.cmake_build import discard_foreign_caches
    build = tmp_path / 'build'
    top = _synthetic_cache(build / 'CMakeCache.txt', '/old/corpus')
    # Nested inside the top-level CMakeFiles, which the top-level removal wipes.
    inside = _synthetic_cache(build / 'CMakeFiles' / 'probe' / 'CMakeCache.txt',
                              '/old/corpus/probe')

    found = discard_foreign_caches(tmp_path / 'overlay', build)

    assert [f.cache for f in found] == [top]
    assert not top.exists() and not inside.exists()


def test_a_cache_that_records_no_root_is_left_alone(tmp_path):
    """No usable ``CMAKE_HOME_DIRECTORY`` — absent, blank, or unreadable — is no
    evidence the coming configure would refuse the cache, so it stays."""
    from src.cmake_build import cache_home_dir, discard_foreign_caches
    build = tmp_path / 'build'
    blank = _synthetic_cache(build / 'CMakeCache.txt', '   ')
    blank_nested = _synthetic_cache(build / 'PROBE' / 'CMakeCache.txt', '\t')

    assert cache_home_dir(blank) is None
    assert cache_home_dir(tmp_path / 'absent' / 'CMakeCache.txt') is None
    assert discard_foreign_caches(tmp_path / 'overlay', build) == []
    assert blank.is_file() and blank_nested.is_file()
    assert discard_foreign_caches(tmp_path / 'overlay', tmp_path / 'absent') == []


def test_nested_probes_at_other_depths_and_names(
        tmp_path, monkeypatch):
    """The rule, over probes that are not LAPACK's shape.

    Every assertion below is placed so that a sweep keyed on LAPACK's
    ``INSTALL`` name or on a fixed depth fails it, while any honest reading of
    ``CMAKE_HOME_DIRECTORY`` passes.

    The tools the whole case needs are checked up front — a Fortran compiler to
    pin the reference side, and CMake with the Ninja generator for the builds
    the builder's own entry points run.  The fixture below is materialised work,
    so a missing tool must be a clean skip rather than a fixture built for
    nothing and a ``check=True`` error further down.
    """
    for tool in ('cmake', 'ninja', 'gfortran'):
        if shutil.which(tool) is None:
            pytest.skip(f'{tool} is required to drive the builder and pin the '
                        f'reference side')
    corpus = _make_corpus(tmp_path)
    candidates = _make_candidates(tmp_path)

    # 0. The reference side: the corpus's nested Fortran is correct and runs.
    subdir, name = _PROBES[1]
    exe = tmp_path / 'secondtst'
    subprocess.run(['gfortran', str(corpus / subdir / f'second_{name}.f'),
                    str(corpus / subdir / f'secondtst_{name}.f'),
                    '-o', str(exe)], check=True, capture_output=True, text=True)
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, (
        f'the reference program must exit 0:\n{run.stderr}')
    assert 'SELF-CHECK OK' in run.stdout, (
        f'the reference program must print its self-check:\n{run.stdout}')

    monkeypatch.setattr(build_lapack, 'LAPACK_ROOT', corpus)

    build_dir = tmp_path / 'build'

    # 1. The baseline: pure Fortran, into the build dir the loop shares with
    #    every later stem.  Each probe configures its own CMake project.
    ok, out = build_lapack._build_fort(build_dir, 4, FFLAGS, clean=True)
    assert ok, f'the pure-Fortran baseline itself must build:\n{out[-2000:]}'

    for subdir, _ in _PROBES:
        nested = build_dir / subdir / 'CMakeCache.txt'
        assert nested.is_file(), (
            f'the baseline must have left a nested try_compile cache at '
            f'{subdir}, otherwise this case is not exercising that depth at '
            f'all:\n{out[-2000:]}')
        assert _cache_home(nested) == corpus / subdir, (
            f'the nested cache at {subdir} must be rooted at the corpus, so '
            f'that the mixed configure collides with it; got '
            f'{_cache_home(nested)!r}')

    # 2. The first stem is promoted to WIP → the mixed build, same directory,
    #    but now the source tree is the overlay.
    build_lapack._setup_build_dir(build_dir, cpp_candidates_dir=candidates)
    state = {'stem_status': {'SRC/foo.f': 'WIP'}}
    ok, out = build_lapack._build_mixed(
        build_dir, state, 4, FFLAGS, CXXFLAGS, clean=False, incremental=False,
        cpp_candidates_dir=candidates)

    assert ok, (
        'the mixed build reuses a build dir whose NESTED try_compile caches '
        'were generated from the corpus source tree, so those probes cannot '
        'reconfigure and the whole configure fails.  A sweep that clears only '
        'the caches it recognises — by name (INSTALL) or by depth (one level) '
        '— misses one of these two and leaves exactly this BUILD_FAIL.  (A '
        'configure that aborts returns ``ok`` False and discards its own '
        'output, so the CMake error is quoted here rather than asserted on.)\n'
        f'{out[-2000:]}')
    assert build_lapack._stem_compiled_as_cpp(build_dir, 'SRC/foo.f',
                                              candidates), (
        'the stem was not compiled from its .cpp in this build')
    # The probes really were configured against the tree this build built:
    # a sweep that dropped the whole probe directory instead of the cache
    # would leave nothing here, and one that skipped the probes would leave
    # the corpus roots in place.
    for subdir, _ in _PROBES:
        nested = build_dir / subdir / 'CMakeCache.txt'
        assert nested.is_file(), (
            f'the mixed build left no nested cache at {subdir} — the probe '
            f'was never configured against the overlay:\n{out[-2000:]}')
        assert _cache_home(nested) == build_dir / 'src_overlay' / subdir, (
            f'the nested cache at {subdir} must belong to the tree this build '
            f'configured; got {_cache_home(nested)!r}, so the probe either '
            f'never re-ran or is still pinned to the corpus')


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))
