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


def test_native_module_widths_agree_with_the_single_file_scanner(
        native_module_dir):
    """The shared-context producer must not disagree with the legacy scanner.

    The legacy per-file scanner reads the widths off the same session context,
    so it is the reference for what the derived facts ought to be.  A
    divergence here means the two derivations disagree about the SAME file —
    exactly the drift the shared derivation exists to remove.
    """
    for int_width, real_width in ((4, 4), (8, 8)):
        ctx = PassContext()
        ctx.int_width = int_width
        ctx.real_width = real_width
        legacy = ModuleUsePass()._scan_module_file_ast(
            os.path.join(native_module_dir, 'm_w.f90'), ctx)
        shared = _derive(native_module_dir, ctx)

        legacy_vars = legacy['m_w']['vars']
        for var, info in legacy_vars.items():
            got = shared[var]['cpp_type']
            want = info['cpp_type']
            assert (got.name, got.size) == (want.name, want.size), (
                f'{var} under int_width={int_width} real_width={real_width}: '
                f'shared derivation says {got.name}/{got.size}B, legacy '
                f'scanner says {want.name}/{want.size}B')
