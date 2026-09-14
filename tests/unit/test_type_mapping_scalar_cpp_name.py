"""
Unit tests for ``src/type_mapping.fortran_scalar_cpp_name`` and its
delegation from the BLOCK DATA emit path.

``fortran_scalar_cpp_name`` is the single authority for Fortran type string
→ C++ scalar type name.  It was promoted from ``src/cpp_ir/blockdata.cpp_type``
(a hand-maintained DUPLICATE of ``_BASE_MAP``/``_fundamental_name`` that
drifted — audit round 13 F2: it missed DOUBLE COMPLEX, naming a 16-byte
member ``f2c_i4``).  These tests lock the type_mapping semantics in
place so a future refactor cannot silently change a type name.

Semantics under test:
  - bare INTEGER/REAL/DOUBLE PRECISION/LOGICAL → f2c_i4/f2c_r4/
    f2c_r8/f2c_l4 (flag-aware width, name invariant)
  - bare COMPLEX → f2c_c8 (f2c_c16 under -r8)
  - DOUBLE COMPLEX → f2c_c16
  - CHARACTER → char; CHARACTER*N → f2c::fstring<N>
  - INTEGER*N/REAL*N/COMPLEX*N/LOGICAL*N/BYTE → the _BASE_MAP entry
    (INTEGER*8 → f2c_i8, REAL*8 → f2c_r8, COMPLEX*8 → f2c_c8,
     COMPLEX*16 → f2c_c16, LOGICAL*1 → f2c_l1, ...)
  - unknown type strings raise, never silently fall back to f2c_i4

The BLOCK DATA layout tests pin the delegation: a mixed DOUBLE COMPLEX /
INTEGER*8 / REAL*8 / COMPLEX*16 block must size 16/8/8/16 and stride the
following members at those widths — the drift that motivated the refactor
(DOUBLE COMPLEX was sized as the default integer, 4 bytes).
"""

import pytest

from src.type_mapping import TypeMappingFlags, fortran_scalar_cpp_name
from src.pipeline_utils import PipelineError


# Expected values follow _BASE_MAP / _fundamental_name (the authority),
# captured literally — not re-derived from shared logic, so drift in
# type_mapping fails loudly.
_I4_R4 = {
    "INTEGER": "f2c_i4", "REAL": "f2c_r4",
    "DOUBLE PRECISION": "f2c_r8", "DOUBLE": "f2c_r8",
    "DOUBLEPRECISION": "f2c_r8", "COMPLEX": "f2c_c8",
    "LOGICAL": "f2c_l4", "BYTE": "f2c_i1",
    "CHARACTER": "char", "CHARACTER*1": "f2c::fstring<1>",
    "CHARACTER*10": "f2c::fstring<10>",
    "DOUBLE COMPLEX": "f2c_c16",
    "INTEGER*1": "f2c_i1", "INTEGER*2": "f2c_i2", "INTEGER*4": "f2c_i4",
    "INTEGER*8": "f2c_i8", "INTEGER*16": "f2c_i16",
    "REAL*4": "f2c_r4", "REAL*8": "f2c_r8", "REAL*16": "f2c_r16",
    "COMPLEX*8": "f2c_c8", "COMPLEX*16": "f2c_c16",
    "COMPLEX*32": "f2c_c32",
    "LOGICAL*1": "f2c_l1", "LOGICAL*2": "f2c_l2", "LOGICAL*4": "f2c_l4",
    "LOGICAL*8": "f2c_l8", "LOGICAL*16": "f2c_l16",
}


class TestFortranScalarCppName:
    def test_matches_base_map_names(self):
        for ftype, expected in _I4_R4.items():
            assert fortran_scalar_cpp_name(ftype) == expected, \
                f"{ftype}: got {fortran_scalar_cpp_name(ftype)}, want {expected}"

    # ── flag awareness moves the NAME, because the name is the width ──

    def test_bare_names_carry_the_flag_width(self):
        # A bare INTEGER/REAL/LOGICAL resolves against the source's flags and
        # is named for the width it got — there is no flag-dependent alias
        # left for a build-time macro to re-point.
        flags = TypeMappingFlags(int_width=8, real_width=8)
        assert fortran_scalar_cpp_name("INTEGER", flags) == "f2c_i8"
        assert fortran_scalar_cpp_name("REAL", flags) == "f2c_r8"
        assert fortran_scalar_cpp_name("LOGICAL", flags) == "f2c_l8"
        default = TypeMappingFlags(int_width=4, real_width=4)
        assert fortran_scalar_cpp_name("INTEGER", default) == "f2c_i4"
        assert fortran_scalar_cpp_name("REAL", default) == "f2c_r4"
        assert fortran_scalar_cpp_name("LOGICAL", default) == "f2c_l4"

    def test_bare_complex_r8_promotes_name(self):
        # Under -r8 the bare COMPLEX member is 16 bytes and stores through
        # f2c_c16 (the runtime's promoted complex).
        assert fortran_scalar_cpp_name("COMPLEX",
                                       TypeMappingFlags(real_width=8)) \
            == "f2c_c16"
        assert fortran_scalar_cpp_name("COMPLEX",
                                       TypeMappingFlags(real_width=4)) \
            == "f2c_c8"

    # ── DOUBLE COMPLEX regression (audit round 13 F2) ─────────────

    def test_double_complex_is_dcomplex(self):
        # The drift this refactor deletes: the old local table missed DOUBLE
        # COMPLEX and fell through to f2c_i4.
        assert fortran_scalar_cpp_name("DOUBLE COMPLEX") == "f2c_c16"
        assert fortran_scalar_cpp_name("DOUBLE COMPLEX",
                                       TypeMappingFlags(int_width=8)) \
            == "f2c_c16"
        assert fortran_scalar_cpp_name("double complex") == "f2c_c16"

    def test_kinded_complex_width_names(self):
        # COMPLEX*8 → f2c_c8, COMPLEX*16 → f2c_c16 (total byte size
        # 8/16 respectively).
        assert fortran_scalar_cpp_name("COMPLEX*8") == "f2c_c8"
        assert fortran_scalar_cpp_name("COMPLEX*16") == "f2c_c16"

    def test_character_lengths(self):
        assert fortran_scalar_cpp_name("CHARACTER*23") == "f2c::fstring<23>"
        assert fortran_scalar_cpp_name("character*10") == "f2c::fstring<10>"

    # ── unknown type strings raise, never silently fall back ──────

    def test_unknown_type_raises(self):
        with pytest.raises(PipelineError):
            fortran_scalar_cpp_name("WIBBLE")

    def test_unknown_kinded_width_raises(self):
        # REAL*2 / COMPLEX*4 are rejected by BOTH gfortran and ifort — the
        # mapping must keep failing loudly, never name them f2c_r4/f2c_c8.
        for ftype in ("REAL*2", "COMPLEX*4", "INTEGER*3"):
            with pytest.raises(PipelineError):
                fortran_scalar_cpp_name(ftype)

    def test_unparsable_character_length_raises(self):
        with pytest.raises(PipelineError):
            fortran_scalar_cpp_name("CHARACTER*(*)")


# ── BLOCK DATA layout delegation (src/cpp_ir/blockdata.py) ──────

def _mixed_block_vars():
    """A COMMON block mixing DOUBLE COMPLEX / INTEGER*8 / REAL*8 / COMPLEX*16."""
    return [
        ("dc", "DOUBLE COMPLEX", []),
        ("i8", "INTEGER*8", []),
        ("r8", "REAL*8", []),
        ("c16", "COMPLEX*16", []),
    ]


class TestBlockDataLayoutDelegation:
    def test_mixed_block_elem_sizes(self):
        # bd_var_offsets sizes each member through type_mapping.fortran_scalar_size.
        # The DOUBLE COMPLEX drift sized dc as 4 and shifted every following
        # member's sequential offset — the concrete bug this refactor removes.
        from src.cpp_ir.blockdata import bd_var_offsets
        offsets, elem_sizes = bd_var_offsets(
            _mixed_block_vars(), {}, TypeMappingFlags())
        assert elem_sizes == {"dc": 16, "i8": 8, "r8": 8, "c16": 16}
        # Sequential fallback strides at the TRUE element sizes: dc at 0,
        # i8 16 bytes in, r8 at 24, c16 at 32.
        assert offsets == {"dc": 0, "i8": 16, "r8": 24, "c16": 32}

    def test_mixed_block_emit_cast_targets(self):
        # The DATA emit path names each member's store through
        # type_mapping.fortran_scalar_cpp_name — DOUBLE COMPLEX and COMPLEX*16
        # both cast f2c_c16*, INTEGER*8 → f2c_i8*, REAL*8 → f2c_r8*.
        from src.cpp_ir.blockdata import build_blockdata_init_stmts
        bd = {
            "common_name": "BLK",
            "vars": _mixed_block_vars(),
            "inits": {"dc": 1, "i8": 2, "r8": 3, "c16": 4},
            "target_types": {},
        }
        layouts = {"blk": {"cpp_name": "blk_", "members": [
            {"name": "dc", "offset": 0, "dimensions": []},
            {"name": "i8", "offset": 16, "dimensions": []},
            {"name": "r8", "offset": 24, "dimensions": []},
            {"name": "c16", "offset": 32, "dimensions": []},
        ]}}
        stmts = build_blockdata_init_stmts(bd, layouts, TypeMappingFlags())
        assert len(stmts) == 4
        expected = [
            ("dc", "f2c_c16*", "0", "1"),
            ("i8", "f2c_i8*", "16", "2"),
            ("r8", "f2c_r8*", "24", "3"),
            ("c16", "f2c_c16*", "32", "4"),
        ]
        for stmt, (member, exp_type, exp_off, exp_payload) in zip(stmts, expected):
            binary = stmt.expr_obj
            cast = binary.left.operand          # CppReinterpretCast
            assert cast.target_type == exp_type, \
                f"{member}: cast {cast.target_type}, want {exp_type}"
            assert cast.inner.right.value == exp_off, \
                f"{member}: offset {cast.inner.right.value}, want {exp_off}"
            assert str(binary.right.value) == exp_payload, \
                f"{member}: payload {binary.right.value}, want {exp_payload}"
