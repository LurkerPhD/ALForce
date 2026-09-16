"""The false-clean guard accepts BOTH places a converted stem can live.

`_stem_compiled_as_cpp` used to look in exactly one place — `<overlay>/<dir>/
<stem>.cpp` — which is where the overlay ADOPTS a corpus source's conversion
(a byte-for-byte replacement of the Fortran it used to hold).  LAPACK's `_64`
mirrors are not adopted that way and never were: they are GENERATED into the
build tree, and only while their input is still Fortran (the CMake helper that
suffixes the names refuses a non-Fortran input).  Once the overlay holds the
base as `.cpp` there is no mirror to generate, so the build takes the
converted twin in place from the `cpp_candidates` tree the overlay links in.

The guard therefore answered "not compiled as C++" for every mirror — 3489 of
them — and `find_bad_apples` aborted on a batch that was green:

    batch judged clean but 21 stem(s) have no .cpp build artifact
    (overlay/apply failure): INSTALL/second_INT_ETIME.f,
    SRC/lapack_64_sources/dsecnd_INT_ETIME_64.f, ...

The stems WERE compiled; the guard looked in one of their two homes.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _builder():
    spec = importlib.util.spec_from_file_location(
        'lapack_builder_under_test',
        ROOT / '.github/skills/lapack-build/scripts/build_lapack.py')
    mod = importlib.util.module_from_spec(spec)
    sys.modules['lapack_builder_under_test'] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope='module')
def bl():
    return _builder()


def _tree(tmp_path: Path, stems, candidate_stems):
    """A build tree shaped like LAPACK's: overlay + the LINKED candidates tree.

    *stems* live IN the overlay (adopted in place); *candidate_stems* live in
    the candidates tree (taken where they are).  Both get the `.cpp.o` the
    guard requires, so the ONLY variable is which home the guard looks in.

    The candidates tree is a REAL directory OUTSIDE the overlay, linked in —
    that is the real arrangement (``_link_cpp_candidates``) and it is what
    made the guard blind: ``Path.rglob`` does not descend a symlinked
    directory, so the overlay's own index never held a mirror's entry and the
    basename fallback had nothing to find.  A fixture with a real directory
    here passes with or without the fix and proves nothing.
    """
    build = tmp_path / 'curr'
    overlay = build / 'src_overlay'
    overlay.mkdir(parents=True)
    (build / 'cpp_candidates').mkdir(parents=True, exist_ok=True)
    (overlay / 'cpp_candidates').symlink_to(build / 'cpp_candidates')

    for stem, in_overlay in list(stems) + list(candidate_stems):
        rel = Path(stem)
        home = (overlay if in_overlay else overlay / 'cpp_candidates') / rel.parent
        home.mkdir(parents=True, exist_ok=True)
        (home / f'{rel.stem}.cpp').write_text('// converted\n')
        obj = build / 'SRC' / 'CMakeFiles' / 't.dir'
        obj.mkdir(parents=True, exist_ok=True)
        (obj / f'{rel.stem}.cpp.o').write_text('')
    return build


def test_a_stem_adopted_into_the_overlay_is_verified(bl, tmp_path):
    """The corpus path: the overlay holds the conversion itself."""
    build = _tree(tmp_path, [('INSTALL/second_INT_ETIME.f', True)], [])
    assert bl._stem_compiled_as_cpp(build, 'INSTALL/second_INT_ETIME.f')


def test_a_generated_mirror_in_the_candidates_tree_is_verified(bl, tmp_path):
    """The `_64` path: the conversion is taken from `cpp_candidates`."""
    build = _tree(tmp_path, [],
                  [('SRC/lapack_64_sources/dsecnd_INT_ETIME_64.f', False)])
    assert bl._stem_compiled_as_cpp(
        build, 'SRC/lapack_64_sources/dsecnd_INT_ETIME_64.f'), (
        'a mirror lives under cpp_candidates; the overlay has no copy of it')


def test_a_blas_mirror_is_verified(bl, tmp_path):
    """BLAS's mirrors nest one level deeper (BLAS/SRC/blas_64_sources)."""
    stem = 'BLAS/SRC/blas_64_sources/scabs1_64.f'
    build = _tree(tmp_path, [], [(stem, False)])
    assert bl._stem_compiled_as_cpp(build, stem)


def test_a_stem_with_no_conversion_anywhere_is_not_verified(bl, tmp_path):
    """The guard must still say NO — that is the false clean it exists for."""
    build = _tree(tmp_path, [('OTHER/ok.f', True)], [])
    assert not bl._stem_compiled_as_cpp(build, 'SUB/never_converted.f')


def test_a_converted_stem_with_no_object_is_not_verified(bl, tmp_path):
    """A `.cpp` with nothing built from it is not evidence it was compiled."""
    build = tmp_path / 'curr'
    (build / 'src_overlay' / 'SUB').mkdir(parents=True)
    (build / 'src_overlay' / 'SUB' / 'A.f.cpp').write_text('')
    (build / 'src_overlay' / 'SUB' / 'A.cpp').write_text('// converted\n')
    assert not bl._stem_compiled_as_cpp(build, 'SUB/A.f')
