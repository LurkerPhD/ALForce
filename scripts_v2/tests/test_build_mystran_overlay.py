"""MYSTRAN overlay cpp_candidates symlink lifecycle tests.

The overlay build compiles generated C++ with
``include_directories(${PROJECT_SOURCE_DIR}/cpp_candidates)``; that path is a
symlink into the pipeline output.  It must be re-pointed when the pipeline
output moves — reconvert writes a fresh ``cpp_candidates`` while a leftover
symlink would keep compiling every batch against stale generated headers
(observed: overlay link stuck on an old ``benchmarks/build_mystran`` dir for
two days while reconverts wrote fresh output elsewhere).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]
                       / '.github' / 'skills' / 'mystran-build' / 'scripts'))

import build_mystran as bm  # noqa: E402


def test_ensure_overlay_repoints_stale_cpp_candidates(tmp_path):
    """Reconvert writes a fresh cpp_candidates; an existing overlay whose
    symlink still points at the old target must be re-pointed."""
    build_dir = tmp_path / 'build'
    build_dir.mkdir()
    stale = tmp_path / 'stale_cpp'
    stale.mkdir()
    fresh = tmp_path / 'fresh_cpp'
    fresh.mkdir()

    overlay = build_dir / 'src_overlay'
    overlay.mkdir()
    link = overlay / 'cpp_candidates'
    link.symlink_to(stale)  # leftover from an earlier target_dir

    out = bm._ensure_overlay(build_dir, cpp_candidates=fresh)
    assert out == overlay
    assert link.is_symlink()
    assert link.resolve() == fresh.resolve()


def test_regenerate_makefiles_repoints_stale_cpp_candidates(tmp_path):
    """The reconvert path (_regenerate_makefiles) must also re-point the
    overlay symlink so the build's include path matches the fresh output."""
    build_dir = tmp_path / 'build'
    build_dir.mkdir()
    stale = tmp_path / 'stale_cpp'
    stale.mkdir()
    fresh = tmp_path / 'fresh_cpp'
    fresh.mkdir()
    (fresh / 'a.cpp').write_text('int a;')

    (build_dir / 'cpp_candidates').symlink_to(fresh)
    overlay = build_dir / 'src_overlay'
    overlay.mkdir()
    link = overlay / 'cpp_candidates'
    link.symlink_to(stale)

    bm._regenerate_makefiles(build_dir, converted=set(), fflags='', cxxflags='')
    assert link.is_symlink()
    assert link.resolve() == fresh.resolve()
