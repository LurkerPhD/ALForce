"""A build dir a pure-Fortran baseline configured must still build the overlay.

Provenance — extracted from the LAPACK EDD cycle that reported
``SRC/lapack_64_sources/slassq_64.f90`` as BUILD_FAIL:

    build_lapack/f2c_log/baseline.log   (pure-Fortran baseline, PASS)
    build_lapack/f2c_log/SRC/slassq_64.log:
        CMake Error: The source
          "build_lapack/curr/src_overlay/CMakeLists.txt"
        does not match the source
          "benchmarks/lapack/CMakeLists.txt"
        used to generate cache.  Re-run cmake with a different source directory.

Root cause — the two build entry points disagree about which directory is
the CMake *source* dir, while ``edd_loop`` hands them the SAME build dir:

  * ``_build_fort``  → ``_cmake_build(LAPACK_ROOT, build_dir, ...)``
    CMakeCache.txt records ``CMAKE_HOME_DIRECTORY = benchmarks/lapack``.
  * ``_build_mixed`` → ``_cmake_build(overlay_dir, build_dir, ...)``
    CMakeCache.txt is reused, but the source dir is now
    ``<build_dir>/src_overlay``.

``reconfigure=True`` does re-run ``cmake``, but CMake refuses to reuse a
cache whose source directory differs — it errors out instead of
reconfiguring, so ``_cmake_build`` returns early and the WHOLE build fails.

The sequence that reaches it is the loop's own baseline step, and it is
deterministic: ``edd_mods.bl_setup`` purges ``ctx.build_curr`` and hands it to
``_setup_build_dir``, then ``bl_build_bench`` runs ``_build_fort`` over that
same directory whenever the PASS set is empty (``bl_n_pass == 0`` — a fresh or
fully-failed state).  The first stem promoted to WIP afterwards goes through
``_build_mixed`` in that directory and dies at configure.  Which stem it is
does not matter — every stem fails identically — and slassq_64's own
converted source was never even compiled (the 0/1 apply is only reported
because the configure never happened).

MYSTRAN cannot hit this: its ``_build_fort`` also builds inside the overlay
(``_ensure_overlay`` then ``_cmake_build(overlay_dir, ...)``), so both paths
name the same source dir.  LAPACK's ``_build_fort`` builds the corpus root.

The judge is the builder's own public pair of entry points, driven in the
order edd_loop drives them, over a miniature corpus — the failure is the
CMake cache identity, not anything about LAPACK's sources.
"""

from __future__ import annotations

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


def test_mixed_build_after_a_pure_fortran_baseline_in_the_same_dir(
        tmp_path, monkeypatch):
    """The loop's baseline → first-WIP sequence must build, and build C++.

    Not a vacuous pass: the pure-Fortran baseline is asserted green first (so
    the build dir really does carry a corpus-rooted CMake cache), and the
    mixed build must then leave the stem compiled from its ``.cpp`` — the
    question ``_stem_compiled_as_cpp`` exists to answer.
    """
    corpus = _make_corpus(tmp_path)
    candidates = _make_candidates(tmp_path)
    monkeypatch.setattr(build_lapack, 'LAPACK_ROOT', corpus)

    build_dir = tmp_path / 'build'

    # 1. The baseline: pure Fortran, into the build dir the loop shares with
    #    every later stem (edd_mods.bl_setup → bl_build_bench, bl_n_pass == 0).
    ok, out = build_lapack._build_fort(build_dir, 4, FFLAGS, clean=True)
    assert ok, f'the pure-Fortran baseline itself must build:\n{out}'
    assert 'CMAKE_HOME_DIRECTORY' in (build_dir / 'CMakeCache.txt').read_text()

    # 2. The first stem is promoted to WIP → the mixed build, same directory.
    build_lapack._setup_build_dir(build_dir, cpp_candidates_dir=candidates)
    state = {'stem_status': {'SRC/foo.f': 'WIP'}}
    ok, out = build_lapack._build_mixed(
        build_dir, state, 4, FFLAGS, CXXFLAGS, clean=False, incremental=False,
        cpp_candidates_dir=candidates)

    assert ok, (
        'the mixed build reuses a build dir whose CMake cache was generated '
        'from a different source directory, so CMake refuses to reconfigure '
        'and the whole build fails — this is the BUILD_FAIL every stem hit '
        f'right after a pure-Fortran baseline:\n{out[-2000:]}')
    assert build_lapack._stem_compiled_as_cpp(build_dir, 'SRC/foo.f',
                                              candidates), (
        'the stem was not compiled from its .cpp in this build')


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))
