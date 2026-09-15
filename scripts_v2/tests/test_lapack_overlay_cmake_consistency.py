"""The overlay must leave NO CMake source list pointing at a replaced .f.

R33.  ``_apply_cpp_replacement`` deletes ``foo.f`` from the overlay and writes
``foo.cpp`` in its place.  Any ``add_executable`` / ``add_library`` / ``set(...)``
in the CMake tree that still names ``foo.f`` then fails at CONFIGURE time:

    CMake Error at .../INSTALL/CMakeLists.txt:17 (add_executable):
      Cannot find source file: ilaver.f

That is fatal for the whole project — not for one target — so every build
(batch, probe, baseline) fails identically no matter which stems it contains.
Observed live: ``find_bad_apples --all-cpp -c f2c_lapack.json`` hit this on the
all-C++ probe, then bisected 6556 -> 2185 -> 729 -> ... to single stems, each
re-failing on the same INSTALL error and finally mislabelling innocent stems
(``SRC/slabad.f``, ``SRC/ilaprec.f``) as F2C_FAIL.

``_enable_cxx_in_cmake`` already knew this class: it token-filters
``SRC/CMakeLists.txt`` precisely because "the overlay swapped ilaenv.f for
ilaenv.cpp and CMake then failed".  But INSTALL/ was never given the same
treatment, so the same defect survived in the same file, half-fixed.

The judge here is deliberately NOT a list of directories: it walks EVERY
CMakeLists.txt in the tree and asserts the invariant that must hold for any
corpus layout — a file the overlay replaced must not still be referenced by a
CMake source list.  A fix that special-cases ``INSTALL`` would pass, and so
would one that handles a directory nobody has thought of yet.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

BUILDER = ROOT / '.github' / 'skills' / 'lapack-build' / 'scripts'
sys.path.insert(0, str(BUILDER))

import build_lapack  # noqa: E402


# ── the invariant, expressed over whatever CMake files exist ──────

# `add_executable(name src...)`, `add_library(name src...)`,
# `set(VAR src...)` — the forms LAPACK uses to name sources directly.
_SOURCE_CMD = re.compile(
    r'^\s*(?:add_executable|add_library|set)\s*\(([^)]*)',
    re.IGNORECASE | re.MULTILINE)


def _referenced_sources(cmake_text: str) -> set[str]:
    """Bare names of every Fortran source a CMake file names directly."""
    out: set[str] = set()
    for m in _SOURCE_CMD.finditer(cmake_text):
        for tok in m.group(1).split():
            if tok.startswith(('$', '"', '#')):
                continue
            if build_lapack._is_fortran_src(Path(tok)):
                out.add(Path(tok).stem.lower())
    return out


def _referenced_files(cmake_text: str) -> set[str]:
    """Bare FILE names (with extension) a CMake file names directly."""
    out: set[str] = set()
    for m in _SOURCE_CMD.finditer(cmake_text):
        for tok in m.group(1).split():
            if tok.startswith(('$', '"', '#')):
                continue
            if build_lapack._is_fortran_src(Path(tok)):
                out.add(Path(tok).name)
    return out


def _make_overlay(tmp_path: Path, layout: dict[str, str],
                  sources: list[str]) -> Path:
    """A miniature LAPACK-shaped tree: {relative cmake path: text} + sources."""
    overlay = tmp_path / 'src_overlay'
    for rel, text in layout.items():
        p = overlay / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    for name in sources:
        p = overlay / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('      SUBROUTINE X\n      END\n')
    return overlay


def _replace_with_cpp(overlay: Path, stems: list[str]) -> None:
    """Mimic _apply_cpp_replacement: .f -> .cpp, .f deleted."""
    for name in stems:
        f = overlay / name
        if f.exists():
            f.with_suffix('.cpp').write_text('// generated\n')
            f.unlink()


# ── the tests ─────────────────────────────────────────────────────

PER_DEPTH_LAYOUT = {
    'CMakeLists.txt': 'project(LAPACK C)\nadd_subdirectory(SRC)\n'
                      'add_subdirectory(INSTALL)\n',
    'SRC/CMakeLists.txt': 'set(ALLAUX ilaenv.f ieeeck.f)\n',
    'INSTALL/CMakeLists.txt':
        'add_executable(testversion ilaver.f LAPACK_version.f)\n',
}


def _violations(overlay: Path) -> list[str]:
    """CMake references that a target cannot resolve — the configure error.

    A name is a violation when the CMake file names a Fortran source that
    sits beside it and is absent, while a ``.cpp`` of the same stem IS there:
    exactly the state that makes CMake report "Cannot find source file".
    """
    out = []
    for cmake in overlay.rglob('CMakeLists.txt'):
        d = cmake.parent
        for fname in _referenced_files(cmake.read_text()):
            src = d / fname
            if src.exists():
                continue
            if src.with_suffix('.cpp').exists():
                out.append(f'{cmake.relative_to(overlay)} names {fname}, '
                           f'which the overlay replaced with a .cpp')
    return out


def test_every_cmake_file_is_consistent_after_a_replacement(tmp_path):
    """THE reproduction: replace an INSTALL source; no CMake file may name it.

    Three phases, so the test cannot pass vacuously:
      1. Before the fix runs, the tree IS inconsistent — this proves the
         judge detects the real defect (pre-fix the live run failed with
         ``Cannot find source file: ilaver.f``).
      2. ``_enable_cxx_in_cmake`` runs.
      3. After the fix, no CMake file names a replaced source.
    """
    overlay = _make_overlay(
        tmp_path, PER_DEPTH_LAYOUT,
        ['SRC/ilaenv.f', 'SRC/ieeeck.f',
         'INSTALL/ilaver.f', 'INSTALL/LAPACK_version.f'])

    _replace_with_cpp(overlay, ['INSTALL/ilaver.f'])

    # 1. The judge must SEE the defect, or phases 2-3 prove nothing.
    assert _violations(overlay), (
        'the consistency judge found nothing wrong with a tree that names a '
        'replaced source — the judge itself is broken')

    build_lapack._enable_cxx_in_cmake(overlay)

    # 3. After the builder's overlay rewrite the tree must be consistent.
    assert not _violations(overlay), (
        'CMake references sources the overlay removed — configure will fail '
        'for the WHOLE project:\n  ' + '\n  '.join(_violations(overlay)))


def test_invariant_holds_at_every_overlay_depth(tmp_path):
    """Derived, not enumerated: sweep several depths and combinations.

    Each layout puts a replaced source in a different CMake file, including
    nested ones, so a fix that patches only the top level or only INSTALL is
    caught.  The assertion is the same invariant for all of them.
    """
    cases = {
        'top': {
            'CMakeLists.txt': 'project(LAPACK C)\n'
                              'set(TOPSRC ilaver.f LAPACK_version.f)\n',
        },
        'src': {
            'CMakeLists.txt': 'project(LAPACK C)\nadd_subdirectory(SRC)\n',
            'SRC/CMakeLists.txt': 'set(SLASRC sgetrf.f sgesvd.f)\n',
        },
        'install': PER_DEPTH_LAYOUT,
        'nested': {
            'CMakeLists.txt': 'project(LAPACK C)\nadd_subdirectory(TESTING)\n',
            'TESTING/CMakeLists.txt': 'add_subdirectory(EIG)\n',
            'TESTING/EIG/CMakeLists.txt': 'set(EIGSRC dchkee.f dget22.f)\n',
        },
    }
    problems = []
    for label, layout in cases.items():
        d = tmp_path / label
        d.mkdir()
        sources = []
        for rel in layout:
            if rel == 'CMakeLists.txt':
                continue
            sources.append(rel.rsplit('/', 1)[0] + '/placeholder.f')
        # Every file named by any CMake file in this layout gets replaced.
        # _referenced_files keeps the real spelling (LAPACK_version.f), so the
        # staged .cpp matches the token the CMake file actually names.
        for rel, text in layout.items():
            base = rel.rsplit('/', 1)[0] if '/' in rel else ''
            for fname in _referenced_files(text):
                sources.append(f'{base}/{fname}' if base else fname)
        overlay = _make_overlay(d, layout, sources)
        _replace_with_cpp(overlay, sources)
        assert _violations(overlay), f'[{label}] judge saw no defect to fix'

        build_lapack._enable_cxx_in_cmake(overlay)

        for v in _violations(overlay):
            problems.append(f'[{label}] {v}')

    assert not problems, ('CMake names replaced sources at some depth:\n  '
                          + '\n  '.join(problems))


def test_the_real_lapack_builder_filters_install(tmp_path):
    """Drive the actual builder function over a real-shaped INSTALL file.

    This is the end-to-end guard: ``_enable_cxx_in_cmake`` must leave the
    INSTALL source lists consistent, exactly as it does for SRC/.  It reads
    the REAL ``benchmarks/lapack/INSTALL/CMakeLists.txt`` (skipped if the
    corpus is absent) so the test cannot go stale against a toy copy.
    """
    real = ROOT / 'benchmarks' / 'lapack'
    if not real.is_dir():
        pytest.skip('benchmarks/lapack not present')

    overlay = tmp_path / 'src_overlay'
    # Minimal tree the function touches: top CMakeLists + SRC + INSTALL.
    (overlay / 'SRC').mkdir(parents=True)
    (overlay / 'INSTALL').mkdir(parents=True)
    (overlay / 'CMakeLists.txt').write_text('project(LAPACK C)\n')
    (overlay / 'SRC' / 'CMakeLists.txt').write_text('project(LAPACK C)\n')
    (overlay / 'INSTALL' / 'CMakeLists.txt').write_text(
        (real / 'INSTALL' / 'CMakeLists.txt').read_text())

    # Stage the replaced stems the way the overlay would: .cpp beside a
    # deleted .f, for the very names INSTALL's CMakeLists hardcodes.
    replaced = []
    for fname in sorted(_referenced_files(
            (real / 'INSTALL' / 'CMakeLists.txt').read_text())):
        src = real / 'INSTALL' / fname
        if src.is_file():
            (overlay / 'INSTALL' / (Path(fname).stem + '.cpp')).write_text(
                '// gen\n')
            replaced.append(Path(fname).stem.lower())
    assert replaced, 'no INSTALL sources found to drive the check'

    build_lapack._enable_cxx_in_cmake(overlay)

    text = (overlay / 'INSTALL' / 'CMakeLists.txt').read_text()
    leftover = [s for s in _referenced_sources(text) if s in set(replaced)]
    assert not leftover, (
        f'_enable_cxx_in_cmake left INSTALL/CMakeLists.txt naming replaced '
        f'sources {leftover} — configure will fail on the whole project')


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))


# ── the inverse direction: a stem that LEAVES the converted set ────

def test_restoring_a_stem_brings_its_fortran_source_back(tmp_path):
    """Leaving the PASS set must undo the replacement, both halves of it.

    ``_apply_cpp_replacement`` deletes the overlay's ``.f`` as well as
    writing the ``.cpp``, so a restore that only removes the ``.cpp``
    leaves the stem with NO source at all — and the CMake token, which the
    rewrite already turned into ``.cpp``, then names a file that does not
    exist.  Observed live: ``INSTALL/ilaver.f`` was TODO in the state (never
    in PASS), yet the overlay had no ``ilaver.f`` and no ``ilaver.cpp``,
    and configure failed with ``Cannot find source file: ilaver.cpp``.

    The regression is invisible in MYSTRAN, whose ``_restore_overlay_stem``
    copies the Fortran source back; LAPACK's only checked that a pristine
    copy exists somewhere.
    """
    overlay = _make_overlay(
        tmp_path, PER_DEPTH_LAYOUT,
        ['SRC/ilaenv.f', 'SRC/ieeeck.f',
         'INSTALL/ilaver.f', 'INSTALL/LAPACK_version.f'])
    _replace_with_cpp(overlay, ['INSTALL/ilaver.f'])
    assert not (overlay / 'INSTALL/ilaver.f').exists()

    assert build_lapack._restore_overlay_stem(overlay, 'INSTALL/ilaver.f')

    # The Fortran source is back...
    assert (overlay / 'INSTALL/ilaver.f').exists(), (
        'restore removed the .cpp but did not bring the .f back — the stem '
        'now has no source at all')
    # ...and the generated pair is gone.
    assert not (overlay / 'INSTALL/ilaver.cpp').exists()
    assert not (overlay / 'INSTALL/ilaver.h').exists()


def test_a_token_reverts_when_its_stem_leaves_the_pass_set(tmp_path):
    """The rewrite is a re-derivation, so a restore reverts the CMake token.

    Live failure this pins: the all-C++ probe converted ``INSTALL/ilaver.f``,
    the rewrite turned the token into ``ilaver.cpp`` and the apply deleted
    the ``.f``; a later build (a batch whose PASS set excludes ``ilaver``)
    restored the ``.f`` — but the token stayed ``ilaver.cpp``, and configure
    died with ``Cannot find source file: ilaver.cpp``.  An append-only
    rewrite cannot pass this: the second call has nothing new to write.
    """
    overlay = _make_overlay(
        tmp_path, PER_DEPTH_LAYOUT,
        ['SRC/ilaenv.f', 'SRC/ieeeck.f',
         'INSTALL/ilaver.f', 'INSTALL/LAPACK_version.f'])

    # The probe: ilaver converts.
    _replace_with_cpp(overlay, ['INSTALL/ilaver.f'])
    build_lapack._enable_cxx_in_cmake(overlay)
    inst = overlay / 'INSTALL' / 'CMakeLists.txt'
    assert 'ilaver.cpp' in inst.read_text()

    # A later batch: ilaver is NOT in the PASS set, so it is restored.
    assert build_lapack._restore_overlay_stem(overlay, 'INSTALL/ilaver.f')
    build_lapack._enable_cxx_in_cmake(overlay)

    text = inst.read_text()
    assert 'ilaver.f' in text, (
        'the CMake token still names ilaver.cpp after the stem was restored '
        'to Fortran — configure will fail on a file that does not exist')
    assert 'ilaver.cpp' not in text
    assert not _violations(overlay), (
        'the overlay references a source it does not have:\n  '
        + '\n  '.join(_violations(overlay)))


def test_a_fully_converted_cmake_file_is_still_revisited(tmp_path):
    """A file must not drop out of the rewrite set by having been rewritten.

    ``_cmake_files_naming_sources`` selects the files the pass visits, and it
    used to test only for a Fortran token.  That made the selection the
    inverse of what the pass needs: once every source in a CMake file had
    been rewritten to ``.cpp``, the file contained no Fortran token, so it
    was excluded — and :func:`_rewrite_fortran_sources`, which is
    bidirectional, could never revert any of its tokens again.

    Live failure this pins: ``BLAS/SRC/CMakeLists.txt`` and
    ``BLAS/TESTING/CMakeLists.txt`` were the only two files in that state,
    and the bisect died on exactly them:

        CMake Error at BLAS/SRC/CMakeLists.txt:121 (add_library):
          Cannot find source file: srotmg.cpp
        CMake Error at BLAS/TESTING/CMakeLists.txt:2 (add_executable):
          Cannot find source file: sblat1.cpp

    The other direction is already covered (a file that still names a ``.f``
    keeps being visited); this is the case where it names only ``.cpp``.
    """
    overlay = _make_overlay(
        tmp_path,
        {'CMakeLists.txt': 'project(LAPACK C)\nadd_subdirectory(BLAS)\n',
         'BLAS/CMakeLists.txt': 'add_subdirectory(SRC)\nadd_subdirectory(TESTING)\n',
         # Every token rewritten: this is the state that used to be skipped.
         'BLAS/SRC/CMakeLists.txt': 'set(SBLAS1 srotmg.cpp srotm.cpp)\n',
         'BLAS/TESTING/CMakeLists.txt':
             'add_executable(xblat1s sblat1.cpp)\n'},
        ['BLAS/SRC/srotmg.f', 'BLAS/SRC/srotm.f', 'BLAS/TESTING/sblat1.f'])

    # The probe converts them...
    _replace_with_cpp(overlay, ['BLAS/SRC/srotmg.f', 'BLAS/TESTING/sblat1.f'])
    build_lapack._enable_cxx_in_cmake(overlay)

    # ...then a later batch restores them, so the overlay holds the .f again.
    assert build_lapack._restore_overlay_stem(overlay, 'BLAS/SRC/srotmg.f')
    assert build_lapack._restore_overlay_stem(overlay, 'BLAS/TESTING/sblat1.f')
    build_lapack._enable_cxx_in_cmake(overlay)

    src = (overlay / 'BLAS' / 'SRC' / 'CMakeLists.txt').read_text()
    assert 'srotmg.f' in src, (
        'BLAS/SRC/CMakeLists.txt was skipped because every token it names is '
        'a .cpp, so its stale srotmg.cpp token was never reverted')
    testing = (overlay / 'BLAS' / 'TESTING' / 'CMakeLists.txt').read_text()
    assert 'sblat1.f' in testing, (
        'BLAS/TESTING/CMakeLists.txt was skipped for the same reason')
    assert not _violations(overlay), (
        'the overlay references a source it does not have:\n  '
        + '\n  '.join(_violations(overlay)))


def test_a_relative_token_resolves_against_its_own_directory(tmp_path):
    """``../INSTALL/x.f`` is rewritten to ``../INSTALL/x.cpp``.

    LAPACK names ``sroundup_lwork`` that way from ``SRC/CMakeLists.txt``.
    Looking for the ``.cpp`` only beside the CMake file finds nothing, so
    the token was left as ``../INSTALL/sroundup_lwork.f`` while the overlay
    had replaced that file — the last remaining configure error in the
    all-C++ build ("Cannot find source file: ../INSTALL/sroundup_lwork.f").
    """
    overlay = _make_overlay(
        tmp_path,
        {'CMakeLists.txt': 'project(LAPACK C)\nadd_subdirectory(SRC)\n',
         'SRC/CMakeLists.txt':
             'set(SLASRC sgetrf.f ../INSTALL/sroundup_lwork.f)\n'},
        ['SRC/sgetrf.f', 'INSTALL/sroundup_lwork.f'])
    _replace_with_cpp(overlay, ['INSTALL/sroundup_lwork.f'])

    build_lapack._enable_cxx_in_cmake(overlay)

    text = (overlay / 'SRC' / 'CMakeLists.txt').read_text()
    assert '../INSTALL/sroundup_lwork.cpp' in text, (
        f'the relative token was not rewritten:\n{text}')
    assert not _violations(overlay), '\n  '.join(_violations(overlay))


def test_homonyms_do_not_collapse_when_the_overlay_is_scanned(tmp_path):
    """N same-named files must not reduce to one name.

    ``_overlay_cpp_stems`` returned ``{p.stem.lower()}`` — the BARE name — and
    its result is fed to ``_restore_overlay_stem``, which resolves by state
    KEY.  LAPACK has 18 ``chkxer_64.f`` (one per ``x*_64_sources`` group), so
    they collapsed to the single name ``chkxer_64``, and
    ``_find_cpp_destination(overlay, 'chkxer_64')`` returns None because the
    exact path does not match and the rglob fallback is ambiguous.

    Every one of those 18 keys is F2C_FAIL, so none is ever converted — but
    the restore still ran, failed to locate them, and left the overlay with
    NEITHER a ``.cpp`` nor a ``.f``.  The test binaries then referenced
    ``chkxer_64_`` with nothing defining it:

        /usr/bin/ld: ... undefined reference to `chkxer_64_'

    which is a link failure naming no file, so the bisect judged it global and
    aborted after finding 33 bad apples.

    The scan must therefore return what the restore consumes: the key.
    """
    layout = {'CMakeLists.txt': 'project(LAPACK C)\nadd_subdirectory(TESTING)\n',
              'TESTING/CMakeLists.txt': 'add_subdirectory(a)\n'}
    sources = ['TESTING/a/chkxer_64.f', 'TESTING/b/chkxer_64.f']
    overlay = _make_overlay(tmp_path, layout, sources)
    # Both become .cpp (the state of the probe before the stems are retired).
    for name in sources:
        p = overlay / name
        p.with_suffix('.cpp').write_text('// generated\n')
        p.unlink()

    stems = build_lapack._overlay_cpp_stems(overlay)
    assert len(stems) == 2, (
        'two same-named files collapsed to one entry '
        f'({sorted(stems)}), so a restore cannot tell them apart and will '
        'locate neither')
    # And each must be resolvable by the function that consumes them.
    for key in stems:
        assert build_lapack._find_cpp_destination(overlay, key) is not None, (
            f'the scanned name {key!r} does not resolve to a file, so '
            '_restore_overlay_stem would skip it and leave the overlay with '
            'no source for that stem at all')
