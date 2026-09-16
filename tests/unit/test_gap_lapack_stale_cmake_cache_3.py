"""A build dir a baseline root-configured must still take the overlay when the
configure nests a ``try_compile`` whose project lives in the source tree.

Provenance — extracted from the LAPACK EDD cycle that reported
``INSTALL/dsecnd_INT_ETIME.f`` as BUILD_FAIL:

    build_lapack/edd_loop.log:
        baseline PASS                                   ← curr/ configured from
                                                          benchmarks/lapack
        STEM [WIP] INSTALL/dsecnd_INT_ETIME.f (1 cpp, 6793 f)
        overlay: 1/1 converted stem(s) as C++
        cmake cache rooted at benchmarks/lapack — discarding it for
          build_lapack/curr/src_overlay
        StemState.BUILD   log: build_lapack/f2c_log/INSTALL/dsecnd_INT_ETIME.log

    build_lapack/f2c_log/INSTALL/dsecnd_INT_ETIME.log:
        CMake Error: The source
          "build_lapack/curr/src_overlay/INSTALL/CMakeLists.txt"
        does not match the source
          "benchmarks/lapack/INSTALL/CMakeLists.txt"
        used to generate cache.  Re-run cmake with a different source directory.
        CMake Error at CMAKE/CheckTimeFunction.cmake:10 (try_compile):
          Failed to configure test project build system.

The stem's converted source is never compiled: ``Configuring incomplete`` is
reached before any object is built, and the ``1/1 converted`` line is only
printed because the configure never happened.  Every stem fails identically —
the failure is a CMake cache's identity, nothing about LAPACK's sources.

Root cause — the *foreign cache* lives in more than one place, and
``_discard_foreign_cache`` only sweeps one of them.  It drops
``<build_dir>/CMakeCache.txt`` when its ``CMAKE_HOME_DIRECTORY`` names another
source tree, which is what lets the mixed configure start at all.  But LAPACK
nests a second CMake project *inside* the build dir: ``CHECK_TIME_FUNCTION``
(``CMAKE/CheckTimeFunction.cmake``) runs

    try_compile(RES ${PROJECT_BINARY_DIR}/INSTALL ${PROJECT_SOURCE_DIR}/INSTALL
                TIMING secondtst_${FUNCTION} ...)

so the test project's build dir is ``<build_dir>/INSTALL`` and its source dir
is ``<src_dir>/INSTALL`` — both derived from whichever tree configured LAST.
``<build_dir>/INSTALL/CMakeCache.txt`` therefore still pins the previous
root's ``INSTALL`` directory, and the try_compile's own configure aborts:

    CMAKE_HOME_DIRECTORY = <corpus>/INSTALL      (from the baseline)
    source under test   = <build_dir>/src_overlay/INSTALL

Unlike the top-level check, this one is a hard error inside the configure, so
it takes the WHOLE configure down (``Configuring incomplete, errors
occurred!``) and ``_cmake_build`` returns False — BUILD_FAIL.

Before c176047f the top-level check fired first and hid this: the mixed
configure never got far enough to reach ``CHECK_TIME_FUNCTION``.  That repair
is what exposed the nested cache, so this is the second half of one defect —
a build dir cannot carry two CMake source roots — not a separate bug.  The
collision is in the *nested* project dir, which no existing case covers: both
``test_gap_lapack_stale_cmake_cache{,_2}.py`` use a miniature corpus that
never runs a ``try_compile``, so neither reaches it.

Brother scan — ``CheckTimeFunction.cmake`` is the only LIVE site of this shape
in LAPACK.  Its ``try_compile`` is the one place where the BINARY dir is nested
under the build dir (``${PROJECT_BINARY_DIR}/INSTALL``) *and* the SOURCE dir is
taken from the source tree (``${PROJECT_SOURCE_DIR}/INSTALL``).  The other
``try_compile`` (``CheckFortranTypeSizes.cmake``) compiles a generated
``CMakeTmp`` file, so it names no source tree directory to collide with.  There
is therefore no second production instance to extract as a variant.

MYSTRAN cannot hit this: its ``_build_fort`` builds inside the overlay, so
both entry points name one source root for both the top-level and nested
caches.

The judge is the builder's own public pair of entry points, driven in the
order edd_loop drives them, over a miniature corpus that nests a try_compile
the way ``CheckTimeFunction.cmake`` does.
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

import build_lapack  # noqa: E402

FFLAGS = '-O2 -fno-automatic'
CXXFLAGS = '-O2'

# LAPACK's own macro (CMAKE/CheckTimeFunction.cmake), reduced to the shape that
# matters: a nested project whose build dir is <binary>/INSTALL and whose
# source dir is <source>/INSTALL.  Both are relative to whichever tree runs the
# configure, which is exactly how the nested cache goes stale.
_CHECK_TIME_FUNCTION_CMAKE = """\
macro(CHECK_TIME_FUNCTION FUNCTION VARIABLE)
  try_compile(RES
    ${PROJECT_BINARY_DIR}/INSTALL
    ${PROJECT_SOURCE_DIR}/INSTALL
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
    """A miniature LAPACK-shaped corpus: one library plus a nested try_compile.

    The nested project is what the two existing stale-cache cases lack — it is
    the second place a CMake cache records a source root inside one build dir.
    """
    corpus = tmp_path / 'corpus'
    (corpus / 'SRC').mkdir(parents=True)
    (corpus / 'INSTALL').mkdir(parents=True)
    (corpus / 'CMAKE').mkdir(parents=True)
    (corpus / 'CMAKE' / 'CheckTimeFunction.cmake').write_text(
        _CHECK_TIME_FUNCTION_CMAKE)
    (corpus / 'CMakeLists.txt').write_text(
        'cmake_minimum_required(VERSION 3.18)\n'
        'project(minilap C Fortran)\n'
        'set(CMAKE_MODULE_PATH "${PROJECT_SOURCE_DIR}/CMAKE" '
        '${CMAKE_MODULE_PATH})\n'
        'include(CheckTimeFunction)\n'
        'set(TIME_FUNC NONE)\n'
        'CHECK_TIME_FUNCTION(INT_ETIME TIME_FUNC)\n'
        'add_subdirectory(SRC)\n')
    # The nested project.  Free of intrinsics on purpose: the case isolates the
    # cache identity, so it must not also depend on a compiler's ETIME.
    (corpus / 'INSTALL' / 'CMakeLists.txt').write_text(
        'cmake_minimum_required(VERSION 3.18)\n'
        'project(TIMING Fortran)\n'
        'add_executable(secondtst_INT_ETIME second_INT_ETIME.f secondtst.f)\n')
    (corpus / 'INSTALL' / 'second_INT_ETIME.f').write_text(
        '      DOUBLE PRECISION FUNCTION SECOND()\n'
        '      SECOND = 0.0D0\n'
        '      END\n')
    (corpus / 'INSTALL' / 'secondtst.f').write_text(
        '      PROGRAM SECONDTST\n'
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


def _cache_home(cache: Path) -> str:
    """The source dir a CMake cache was generated from."""
    text = cache.read_text()
    m = re.search(r'^CMAKE_HOME_DIRECTORY:INTERNAL=(.+)$', text, re.MULTILINE)
    assert m, f'{cache} has no CMAKE_HOME_DIRECTORY to reuse'
    return m.group(1)


def test_mixed_build_after_a_baseline_that_nested_a_try_compile(
        tmp_path, monkeypatch):
    """The loop's baseline → first-WIP sequence, with a nested try_compile.

    Not a vacuous pass: step 0 pins the corpus's nested Fortran as correct and
    running, step 1 is asserted green AND asserted to have left a nested cache
    rooted at the corpus's own ``INSTALL`` (so step 2 collides for the right
    reason, in the nested project dir rather than the top-level one), and step 2
    must have really compiled the stem from its ``.cpp`` — the question
    ``_stem_compiled_as_cpp`` exists to answer, and the evidence that the
    configure got past ``CHECK_TIME_FUNCTION`` instead of dying in it.
    """
    corpus = _make_corpus(tmp_path)
    candidates = _make_candidates(tmp_path)

    # 0. The reference side: the corpus's Fortran is correct and runs.
    if shutil.which('gfortran') is None:
        pytest.skip('gfortran is required to pin the reference side')
    exe = tmp_path / 'secondtst'
    subprocess.run(['gfortran', str(corpus / 'INSTALL' / 'second_INT_ETIME.f'),
                    str(corpus / 'INSTALL' / 'secondtst.f'), '-o', str(exe)],
                   check=True, capture_output=True, text=True)
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, (
        f'the reference program must exit 0:\n{run.stderr}')
    assert 'SELF-CHECK OK' in run.stdout, (
        f'the reference program must print its self-check:\n{run.stdout}')

    monkeypatch.setattr(build_lapack, 'LAPACK_ROOT', corpus)

    build_dir = tmp_path / 'build'

    # 1. The baseline: pure Fortran, into the build dir the loop shares with
    #    every later stem.  Its configure runs CHECK_TIME_FUNCTION, which
    #    configures the INSTALL project as its own CMake project.
    ok, out = build_lapack._build_fort(build_dir, 4, FFLAGS, clean=True)
    assert ok, f'the pure-Fortran baseline itself must build:\n{out[-2000:]}'

    nested_cache = build_dir / 'INSTALL' / 'CMakeCache.txt'
    assert nested_cache.is_file(), (
        'the baseline must have left a nested try_compile cache, otherwise '
        f'this case is not exercising the second cache at all:\n{out[-2000:]}')
    nested_home = _cache_home(nested_cache)
    assert Path(nested_home) == corpus / 'INSTALL', (
        'the nested cache must be rooted at the corpus INSTALL dir, so that '
        f'the mixed configure collides with it; got {nested_home!r}')

    # 2. The first stem is promoted to WIP → the mixed build, same directory,
    #    but now the source tree is the overlay.
    build_lapack._setup_build_dir(build_dir, cpp_candidates_dir=candidates)
    state = {'stem_status': {'SRC/foo.f': 'WIP'}}
    ok, out = build_lapack._build_mixed(
        build_dir, state, 4, FFLAGS, CXXFLAGS, clean=False, incremental=False,
        cpp_candidates_dir=candidates)

    assert ok, (
        'the mixed build reuses a build dir whose NESTED try_compile cache was '
        'generated from the corpus source tree, so the try_compile cannot '
        'reconfigure and the whole configure fails — this is the BUILD_FAIL '
        'every stem hit right after a pure-Fortran baseline:\n'
        f'{out[-2000:]}')
    assert 'does not match the source' not in out, (
        f'a foreign CMake cache reached a configure:\n{out[-2000:]}')
    assert build_lapack._stem_compiled_as_cpp(build_dir, 'SRC/foo.f',
                                              candidates), (
        'the stem was not compiled from its .cpp in this build')


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))
