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


# ── anti-contamination (SB-HEXA) hard guard ─────────────────────────
# The whole-tree restore in _build_mixed was introduced by 4f29ed88 to fix
# the SB-HEXA all-cpp bisect bug: find_bad_apples changes the temporary
# PASS set between batches, and a .cpp applied by a previous batch must not
# stay behind and contaminate later builds.  M4 replaces it with a TARGETED
# restore of only the stems that left the converted set — these tests pin
# that the contamination failure mode stays closed.

def _make_overlay_with_cpp(overlay: Path, origin_root: Path,
                           cpp_stems=('X',), fortran_stems=('Y',)):
    """Build a fake overlay (already-existing, at *overlay*) whose Source/
    has the *cpp_stems* in C++ mode (X.cpp present, X.f90 absent) and the
    *fortran_stems* in Fortran mode (Y.f90 only).

    The overlay is pre-built (as if a previous _build_mixed created it), so
    _ensure_overlay takes the ``already exists`` path and never runs the
    full copytree from MYSTRAN_ROOT — the test does not need the real
    MYSTRAN source tree.
    """
    src = overlay / 'Source'
    src.mkdir(parents=True)
    for s in cpp_stems:
        (src / f'{s}.cpp').write_text(f'// converted {s}')
        (src / f'{s}.h').write_text('// header')
    for s in fortran_stems:
        (src / f'{s}.f90').write_text(f'program {s}')
    # origin_root holds the ORIGINAL Fortran sources (MYSTRAN_ROOT/Source
    # equivalent) that a restore should bring back.
    o = origin_root / 'Source'
    o.mkdir(parents=True)
    for s in cpp_stems + fortran_stems:
        (o / f'{s}.f90').write_text(f'program {s} ! original')
    return overlay / 'Source'


def _run_build_mixed_no_cmake(bm_mod, build_dir, state, monkeypatch,
                              prev_converted, cpp_candidates):
    """Drive _build_mixed with _cmake_build/_setup_build_dir stubbed out so
    no real cmake/ninja runs; capture the (reconfigure, args) and the build
    output that the real path would have used."""
    calls = []

    def fake_cmake(*a, **kw):
        calls.append({'kwargs': kw})
        return True, 'built'

    def fake_setup(*a, **kw):
        return None

    monkeypatch.setattr(bm_mod, '_cmake_build', fake_cmake)
    monkeypatch.setattr(bm_mod, '_setup_build_dir', fake_setup)
    ok, out = bm_mod._build_mixed(
        build_dir, state, jobs=4, fflags='', cxxflags='',
        clean=False, incremental=True,
        cpp_candidates_dir=cpp_candidates,
        prev_converted=prev_converted)
    return ok, calls, out


def test_build_mixed_removes_leftover_cpp_of_removed_stem(tmp_path, monkeypatch):
    """The SB-HEXA guard: a stem that LEFT the converted set must have its
    leftover .cpp/.h removed and its original Fortran source restored —
    otherwise the next batch compiles it as C++ and contaminates the build.
    The per-stem restore detail rides the returned build output (so it lands
    in the batch's bisect log), not a per-stem console line."""
    build_dir = tmp_path / 'build'
    src = _make_overlay_with_cpp(build_dir / 'src_overlay',
                                 tmp_path / 'origin')
    monkeypatch.setattr(bm, 'MYSTRAN_ROOT', tmp_path / 'origin')

    state = {'stem_status': {'X.f90': 'TODO',   # X dropped out of PASS
                             'Y.f90': 'PASS'}}
    prev_converted = {'X.f90', 'Y.f90'}          # last batch had both C++
    ok, calls, out = _run_build_mixed_no_cmake(bm, tmp_path / 'build', state,
                                               monkeypatch, prev_converted,
                                               tmp_path / 'cpp_candidates')

    assert ok
    # X was restored to Fortran: no .cpp/.h, original .f back
    assert not (src / 'X.cpp').exists()
    assert not (src / 'X.h').exists()
    assert (src / 'X.f90').read_text() == 'program X ! original'
    # Y stays C++ (still in the current set)
    assert (src / 'Y.cpp').exists() or (src / 'Y.f90').exists()
    # removed stem → need_reconfigure=True → reconfigure=True was requested
    assert calls and calls[0]['kwargs'].get('reconfigure') is True
    # restore detail is in the returned output, not on the console
    assert 'restored overlay stem to Fortran: X.f90' in out


def test_build_mixed_restores_probe_leftovers_when_prev_none(tmp_path,
                                                             monkeypatch):
    """The probe→batch1 gap: a fresh run's all-cpp probe converts EVERY
    stem and never records a previous converted set (prev_converted=None),
    so the targeted restore no-op'd and the probe's leftover .cpp
    contaminated every batch build (2026-08-28: batches 229→77→26→9→3→1
    all failed on unrelated TODO-stem compile errors; an innocent PASS
    stem was misjudged a bad apple).  With prev_converted=None the overlay
    itself must be the source of truth: any .cpp not in pass_wip is a
    leftover and goes back to Fortran, while pass_wip stems keep their
    .cpp (so unchanged stems keep mtimes for ninja reuse)."""
    build_dir = tmp_path / 'build'
    src = _make_overlay_with_cpp(build_dir / 'src_overlay',
                                 tmp_path / 'origin',
                                 cpp_stems=('X', 'Y'),
                                 fortran_stems=('Z',))
    monkeypatch.setattr(bm, 'MYSTRAN_ROOT', tmp_path / 'origin')
    # Probe leftovers: X (converted by the probe, NOT in pass_wip) and Y
    # (also converted by the probe, but in pass_wip).  Z never converted.
    state = {'stem_status': {'X.f90': 'TODO', 'Y.f90': 'PASS',
                             'Z.f90': 'TODO'}}
    cpp = tmp_path / 'cpp_candidates'
    cpp.mkdir(parents=True)
    (cpp / 'Y.cpp').write_text('// Y cpp')

    ok, calls, out = _run_build_mixed_no_cmake(bm, tmp_path / 'build', state,
                                               monkeypatch,
                                               prev_converted=None,
                                               cpp_candidates=cpp)
    assert ok
    # X was a probe leftover → restored to Fortran
    assert not (src / 'X.cpp').exists()
    assert (src / 'X.f90').read_text() == 'program X ! original'
    assert 'restored overlay stem to Fortran: X' in out
    # Y is in pass_wip → stays C++ (and was re-applied from cpp_candidates
    # if its .cpp was removed by the restore pass)
    assert (src / 'Y.cpp').exists()
    # Z untouched (Fortran both ways)
    assert (src / 'Z.f90').exists()
    assert not (src / 'Z.cpp').exists()


def test_build_mixed_no_restore_keeps_output_clean(tmp_path, monkeypatch):
    """When no stem left the converted set, no restore detail is emitted and
    the output is just the cmake build output."""
    build_dir = tmp_path / 'build'
    src = _make_overlay_with_cpp(build_dir / 'src_overlay',
                                 tmp_path / 'origin',
                                 cpp_stems=('X', 'Y'))
    monkeypatch.setattr(bm, 'MYSTRAN_ROOT', tmp_path / 'origin')
    state = {'stem_status': {'X.f90': 'PASS', 'Y.f90': 'PASS'}}
    prev_converted = {'X.f90', 'Y.f90'}           # unchanged
    cpp = tmp_path / 'cpp_candidates'
    cpp.mkdir(parents=True)
    (cpp / 'X.cpp').write_text('// X cpp')
    (cpp / 'Y.cpp').write_text('// Y cpp')

    ok, calls, out = _run_build_mixed_no_cmake(bm, tmp_path / 'build', state,
                                               monkeypatch, prev_converted,
                                               tmp_path / 'cpp_candidates')
    assert ok
    assert 'restored overlay stem' not in out
    assert out == 'built'


def test_build_mixed_keeps_incremental_when_no_stem_changed(tmp_path,
                                                            monkeypatch):
    """When the converted set is unchanged (prev == cur), NO file is touched
    and the incremental reconfigure=False path is taken — the perf win of M4
    and the proof that unchanged stems keep their mtime for ninja reuse."""
    build_dir = tmp_path / 'build'
    src = _make_overlay_with_cpp(build_dir / 'src_overlay',
                                 tmp_path / 'origin',
                                 cpp_stems=('X', 'Y'))
    monkeypatch.setattr(bm, 'MYSTRAN_ROOT', tmp_path / 'origin')

    state = {'stem_status': {'X.f90': 'PASS', 'Y.f90': 'PASS'}}
    prev_converted = {'X.f90', 'Y.f90'}           # unchanged

    # cpp_candidates must exist and hold the .cpp for the converted stems,
    # else _apply_cpp_replacement can't find them and need_reconfigure fires.
    cpp = tmp_path / 'cpp_candidates'
    cpp.mkdir(parents=True)
    (cpp / 'X.cpp').write_text('// X cpp')
    (cpp / 'Y.cpp').write_text('// Y cpp')

    # capture mtimes before
    mtimes = {}
    for p in src.rglob('*'):
        if p.is_file():
            mtimes[str(p.relative_to(src))] = p.stat().st_mtime

    ok, calls, _ = _run_build_mixed_no_cmake(bm, tmp_path / 'build', state,
                                             monkeypatch, prev_converted,
                                             tmp_path / 'cpp_candidates')

    assert ok
    # nothing changed on disk
    for p in src.rglob('*'):
        if p.is_file():
            rel = str(p.relative_to(src))
            assert p.stat().st_mtime == mtimes[rel], f'{rel} mtime changed'
    # incremental path: reconfigure=False
    assert calls and calls[0]['kwargs'].get('reconfigure') is False
