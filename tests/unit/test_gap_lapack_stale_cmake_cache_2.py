"""A build dir the mixed overlay configured must still take a pure-Fortran build.

Provenance — extracted from the LAPACK EDD cycle that reported
``SRC/slassq.f90`` as BUILD_FAIL:

    build_lapack/edd_loop.log:
        [0(0.0%) | 0(0.0%) | 0(0.0%) | 28(100.0%)] 28 stems   ← no PASS yet
        baseline build → purging build_lapack/curr
        baseline PASS
        STEM [WIP] SRC/slassq.f90 (1 cpp, 6793 f)
        StemState.BUILD   log: build_lapack/f2c_log/SRC/slassq.log

    build_lapack/f2c_log/SRC/slassq.log:
        CMake Error: The source
          "build_lapack/curr/src_overlay/CMakeLists.txt"
        does not match the source
          "benchmarks/lapack/CMakeLists.txt"
        used to generate cache.  Re-run cmake with a different source directory.

Root cause — the builder's two entry points disagree about which directory is
the CMake *source* dir while ``edd_loop`` hands them the SAME build dir
(``ctx.build_curr``):

  * ``_build_fort``  → ``_cmake_build(LAPACK_ROOT, build_dir, ...)``
  * ``_build_mixed`` → ``_cmake_build(<build_dir>/src_overlay, build_dir, ...)``

CMakeCache.txt pins ``CMAKE_HOME_DIRECTORY`` on the first configure and refuses
to reuse the cache from a different source dir, so ``reconfigure=True`` cannot
rescue it — the second entry point dies at configure and the WHOLE build
fails.  Nothing about the converted source is involved: the 0/1 apply the
overlay reports is only printed because the configure never happened.

The direction the loop actually hit (pure-Fortran baseline → first WIP
promotion) is pinned by ``test_gap_lapack_stale_cmake_cache.py``.  This case
pins the SYMMETRIC direction, which that one does not: a build dir the mixed
overlay configured, handed to a pure-Fortran build with the default
``clean=False``.  Both directions are one defect — a build dir cannot be
shared by two entry points that name different source roots — and one repair
closes both, so this case is the second half of the same reproduction rather
than a separate bug.

Honest scope: the reverse direction is currently LATENT, not live.
``_build_fort``'s one non-test caller is ``bench.ensure_origin``, which passes
``clean=True`` and so deletes the colliding cache first, hiding the trap.  The
case therefore pins the public contract ``_build_fort(clean=False)`` promises
(documented in its own signature: reuse the dir and let an incremental build
decide) rather than an observed loop crash.  If the TDD repair unifies both
entry points on one source root, both cases go green together.

MYSTRAN cannot hit either: its ``_build_fort`` builds inside the overlay
(``_ensure_overlay`` then ``_cmake_build(overlay_dir, ...)``), so both paths
name the same source dir.  LAPACK's ``_build_fort`` builds the corpus root.

The judge is the builder's own public pair of entry points, driven over a
miniature corpus — the failure is the CMake cache identity, not anything about
LAPACK's sources.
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


def _make_corpus(tmp_path: Path) -> Path:
    """A miniature LAPACK-shaped corpus: one Fortran library in SRC/."""
    corpus = tmp_path / 'corpus'
    (corpus / 'SRC').mkdir(parents=True)
    (corpus / 'CMakeLists.txt').write_text(
        'project(minilap Fortran)\nadd_subdirectory(SRC)\n')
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


def _cache_home(build_dir: Path) -> str:
    """The source dir the build dir's CMake cache was generated from."""
    text = (build_dir / 'CMakeCache.txt').read_text()
    m = re.search(r'^CMAKE_HOME_DIRECTORY:INTERNAL=(.+)$', text, re.MULTILINE)
    assert m, 'the build dir has no CMakeCache HOME_DIRECTORY to reuse'
    return m.group(1)


def test_pure_fortran_build_after_a_mixed_build_in_the_same_dir(
        tmp_path, monkeypatch):
    """Mixed build first, pure-Fortran build second, one shared build dir.

    Not a vacuous pass: step 0 pins the miniature corpus as correct Fortran,
    step 1 is asserted green AND asserted to have rooted the cache at
    ``src_overlay`` (so the collision in step 2 is for the right reason), and
    step 2 must have really rebuilt the library — the evidence the entry point
    reached a compiler rather than dying at configure.
    """
    corpus = _make_corpus(tmp_path)
    candidates = _make_candidates(tmp_path)

    # 0. The reference side: the corpus's Fortran is correct and runs.
    if shutil.which('gfortran') is None:
        pytest.skip('gfortran is required to pin the reference side')
    driver = tmp_path / 'driver.f'
    driver.write_text("      PROGRAM DRIVER\n"
                      "      CALL FOO\n"
                      "      PRINT *, 'SELF-CHECK OK'\n"
                      "      END\n")
    exe = tmp_path / 'driver'
    subprocess.run(['gfortran', str(corpus / 'SRC' / 'foo.f'),
                    str(driver), '-o', str(exe)], check=True,
                   capture_output=True, text=True)
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, f'the reference program must exit 0:\n{run.stderr}'
    assert 'SELF-CHECK OK' in run.stdout, (
        f'the reference program must print its self-check:\n{run.stdout}')

    monkeypatch.setattr(build_lapack, 'LAPACK_ROOT', corpus)

    build_dir = tmp_path / 'build'

    # 1. The mixed build: promotes the one WIP stem, so the overlay becomes
    #    this build dir's CMake source directory.
    build_lapack._setup_build_dir(build_dir, cpp_candidates_dir=candidates)
    state = {'stem_status': {'SRC/foo.f': 'WIP'}}
    ok, out = build_lapack._build_mixed(
        build_dir, state, 4, FFLAGS, CXXFLAGS, clean=False, incremental=False,
        cpp_candidates_dir=candidates)
    assert ok, f'the mixed build itself must succeed:\n{out[-2000:]}'
    home = _cache_home(build_dir)
    assert home.endswith('src_overlay'), (
        f'the mixed build must have rooted the cache at the overlay, so that '
        f'the next build collides with it; got {home!r}')

    # 2. A pure-Fortran build into that same dir, with the default
    #    clean=False — the source dir is now the corpus root, not the overlay.
    #    Remove the library first: a step-2 that "succeeds" without rebuilding
    #    it would be a no-op success, not a build.
    library = build_dir / 'SRC' / 'libminilap.a'
    assert library.is_file(), 'the mixed build produced no library to rebuild'
    library.unlink()

    ok, out = build_lapack._build_fort(build_dir, 4, FFLAGS, clean=False)

    assert ok, (
        'the pure-Fortran build reuses a build dir whose CMake cache was '
        'generated from the overlay, so CMake refuses to reconfigure and the '
        'whole build fails — the same BUILD_FAIL as the reverse order, which '
        f'the loop hits right after a pure-Fortran baseline:\n{out[-2000:]}')
    # Fix-agnostic: whether the repair re-roots the cache, wipes it, or moves
    # this entry point into the overlay, the library must come back.  Asserting
    # the revived object were ``foo.f.o`` would instead pin one repair — an
    # entry point unified on the overlay would legitimately rebuild ``foo.cpp``.
    assert library.is_file(), (
        'the build reported success but did not rebuild the removed library — '
        'the entry point never reached a compiler')


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))
