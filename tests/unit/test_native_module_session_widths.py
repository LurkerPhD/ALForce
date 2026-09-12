"""The native-module derivation must adopt the SESSION's compilation config.

A native (unconverted) module's declarations are derived in a dedicated
``PassContext`` so the shared derivation can resolve a selector declared in
another file.  That context has defaults (``int_width=4``, ``real_width=8``),
so unless it is explicitly configured from the session context every implied
width comes out wrong: under ``-i8`` a module's ``INTEGER`` derives as 4 bytes
and under ``-r4`` its ``REAL`` as 8 — a silent ABI mismatch against the native
Fortran that actually defines the storage.

The historical single-file scanner read these widths straight off the session
context, which is why this only appeared once the derivation moved.  The
divergence is in the derived FACTS (the ``size`` field of the fundamental
type), which ``common_layout`` / ``equiv_hir`` treat as authoritative, so it
is asserted here rather than through an end-to-end output diff.
"""

import os
import tempfile

import pytest

import src.cpp_ir  # noqa: F401  (break the type_mapping circular import)
from src.passes.infrastructure import PassContext
from src.passes.module_use_pass import ModuleUsePass

# One declaration per width that moves with a compiler flag:
#   INTEGER      → the integer default (``-i8``)
#   REAL         → the real default    (``-r4``)
#   REAL(8)      → explicit, must NOT move
#   INTEGER(4)   → explicit, must NOT move
_SOURCE = """module m_w
  implicit none
  integer :: icount = 7
  real :: rval = 1.0
  real(8) :: dval = 1.0d0
  integer(4) :: ival = 7
end module m_w
"""

_EXPECTED = {
    # (int_width, real_width) -> {var: (cpp name, size in bytes)}
    (4, 4): {
        'icount': ('f2c_integer', 4),
        'rval': ('f2c_real', 4),
        'dval': ('f2c_r8', 8),
        'ival': ('f2c_i4', 4),
    },
    (8, 8): {
        'icount': ('f2c_integer', 8),
        'rval': ('f2c_real', 8),
        'dval': ('f2c_r8', 8),
        'ival': ('f2c_i4', 4),
    },
}


@pytest.fixture
def native_module_dir():
    """A directory holding one native (unconverted) Fortran module."""
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, 'm_w.f90'), 'w') as f:
            f.write(_SOURCE)
        yield d


def _derive(d, ctx):
    """Derive the native module's facts through the shared-context producer."""
    by_path, _sources = ModuleUsePass()._build_native_module_index(
        ctx, {d}, set())
    info = by_path.get(os.path.join(d, 'm_w.f90'), {})
    return info.get('m_w', {}).get('vars', {})


@pytest.mark.parametrize('int_width,real_width', [(4, 4), (8, 8)])
def test_native_module_widths_follow_the_session_config(
        native_module_dir, int_width, real_width):
    """A native module's implied widths must match the session's flags."""
    ctx = PassContext()
    ctx.int_width = int_width
    ctx.real_width = real_width
    vars_ = _derive(native_module_dir, ctx)

    expected = _EXPECTED[(int_width, real_width)]
    assert set(vars_) == set(expected), (
        f'derived variables {sorted(vars_)} != expected {sorted(expected)}')
    for var, (name, size) in expected.items():
        cpp_type = vars_[var]['cpp_type']
        assert (cpp_type.name, cpp_type.size) == (name, size), (
            f'{var}: derived {cpp_type.name}/{cpp_type.size}B, expected '
            f'{name}/{size}B under int_width={int_width} '
            f'real_width={real_width}')


def test_native_module_widths_agree_across_the_two_entry_points(
        native_module_dir):
    """The index and the single-file entry point are the SAME derivation.

    ``_scan_module_file`` (one file, for a source the index did not reach) and
    ``_derive_native_modules`` (the shared-context index) must not disagree
    about the same file — that is the drift the single derivation exists to
    remove.  Both are exercised here on the same source and config.
    """
    for int_width, real_width in ((4, 4), (8, 8)):
        ctx = PassContext()
        ctx.int_width = int_width
        ctx.real_width = real_width
        single = ModuleUsePass()._scan_module_file(
            os.path.join(native_module_dir, 'm_w.f90'), ctx)
        shared = _derive(native_module_dir, ctx)

        assert set(single) == {'m_w'}, f'modules {sorted(single)}'
        single_vars = single['m_w']['vars']
        assert set(single_vars) == set(shared), (
            f'variables {sorted(single_vars)} vs {sorted(shared)}')
        for var, info in single_vars.items():
            got = shared[var]['cpp_type']
            want = info['cpp_type']
            assert (got.name, got.size) == (want.name, want.size), (
                f'{var} under int_width={int_width} real_width={real_width}: '
                f'index says {got.name}/{got.size}B, single-file entry point '
                f'says {want.name}/{want.size}B')


def test_a_subroutine_name_does_not_claim_a_module_name(tmp_path):
    """Only MODULE units enter the module→file table.

    A SUBROUTINE/FUNCTION/PROGRAM unit also has a ``name``.  Recording it
    would let a file walked earlier claim a name a real MODULE elsewhere
    owns, so that module's exports would be silently dropped — the using
    unit then lowers against no type info at all.

    ``aaa.f90`` sorts before ``zzz.f90``, so without the MODULE-only guard
    the subroutine wins the name and the real module disappears.
    """
    (tmp_path / 'aaa.f90').write_text(
        'subroutine shared_mod()\n  implicit none\nend subroutine shared_mod\n')
    (tmp_path / 'zzz.f90').write_text(
        'module shared_mod\n  implicit none\n  integer :: payload = 42\n'
        'end module shared_mod\n')

    ctx = PassContext()
    by_path, sources = ModuleUsePass()._build_native_module_index(
        ctx, {str(tmp_path)}, set())

    assert sources.get('shared_mod') == str(tmp_path / 'zzz.f90'), (
        f"the module name was claimed by {sources.get('shared_mod')!r}")
    info = by_path.get(str(tmp_path / 'zzz.f90'), {})
    assert 'shared_mod' in info, f'modules in zzz.f90: {sorted(info)}'
    assert 'payload' in info['shared_mod']['vars'], (
        'the real module\'s exports were dropped')


def test_an_unrelated_module_cannot_supply_a_derived_type(tmp_path):
    """The shared context is limited to the USE closure — not the whole tree.

    Path A's module-variable scope is first-declaration-wins, so lowering
    unrelated modules into one shared context lets a like-named variable
    supply the type for another module's.  Here a sibling directory (outside
    the converted unit's tree, as the index's parent tier reaches) declares
    an ARRAY ``x``; deriving b_mod through the full index would take that
    array's shape for b_mod's scalar ``integer :: x``.

    ``_closure_sources`` must exclude the sibling: it is not reachable from
    ``b_mod`` through USE.
    """
    work = tmp_path / 'work'
    sib = tmp_path / 'sibling'
    work.mkdir()
    sib.mkdir()
    (work / 'b_mod.f90').write_text(
        'module b_mod\n  implicit none\n  integer :: x = 7\nend module b_mod\n')
    # Not reachable from b_mod; would collide on the name `x`.
    (sib / 'other_mod.f90').write_text(
        'module other_mod\n  implicit none\n  real(8) :: x(4)\n'
        'end module other_mod\n')

    mup = ModuleUsePass()
    parsed: dict = {}
    sources: dict = {}
    mup._index_native_sources({str(work), str(sib)}, set(), parsed, sources)
    assert 'other_mod' in sources, f'index should see the sibling: {sources}'

    closure = mup._closure_sources(parsed, sources, {'b_mod'})
    assert closure == {str(work / 'b_mod.f90')}, (
        f'the unrelated sibling leaked into the closure: {sorted(closure)}')

    ctx = PassContext()
    by_path = mup._build_indexed(ctx, parsed, sources, {'b_mod'})
    info = by_path[str(work / 'b_mod.f90')]['b_mod']
    cpp_type = info['vars']['x']['cpp_type']
    assert (cpp_type.name, cpp_type.size) == ('f2c_integer', 4), (
        f"b_mod.x derived as {cpp_type!r} — an unrelated module's array `x` "
        f'supplied the type')
