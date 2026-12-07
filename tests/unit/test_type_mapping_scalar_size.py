"""
Unit tests for ``src/type_mapping.fortran_scalar_size``.

``fortran_scalar_size`` is the single authority for Fortran type string →
byte size.  It was promoted from ``CommonLayoutPass._fort_type_size`` (a
hand-maintained DUPLICATE of ``_SIZE_MAP``/``_fundamental_size`` that
drifted — audit round 12 F7: it missed DOUBLE COMPLEX, sizing a two-member
COMMON block 8 bytes where the runtime binder strides 16).  These tests
lock the original COMMON-layout fallback semantics in place so a future
refactor of type_mapping cannot silently change a byte size.

Semantics under test (all flag-aware where the original was flag-aware):
  - bare INTEGER/LOGICAL      → int_width
  - bare REAL                 → real_width
  - bare COMPLEX              → real_width * 2
  - DOUBLE PRECISION / DOUBLE → 8  (double_precision_size)
  - DOUBLE COMPLEX            → 16
  - CHARACTER                 → 1;  CHARACTER*N → N
  - INTEGER*N/REAL*N/COMPLEX*N/LOGICAL*N → N  (TOTAL byte size:
    COMPLEX*16 → 16, never a component width)
"""

import pytest

from alforce.type_mapping import TypeMappingFlags, fortran_scalar_size
from alforce.pipeline_utils import PipelineError


# Expected values captured from the original CommonLayoutPass._fort_type_size
# table (deleted in the same refactor) — literal, not re-derived from shared
# logic, so drift in type_mapping fails loudly.
_I4_R4 = {
    "INTEGER": 4, "REAL": 4, "DOUBLE PRECISION": 8, "DOUBLE": 8,
    "COMPLEX": 8, "LOGICAL": 4, "CHARACTER": 1, "CHARACTER*1": 1,
    "CHARACTER*10": 10, "DOUBLE COMPLEX": 16,
    "INTEGER*1": 1, "INTEGER*2": 2, "INTEGER*4": 4, "INTEGER*8": 8,
    "INTEGER*16": 16,
    "REAL*4": 4, "REAL*8": 8, "REAL*16": 16,
    "COMPLEX*8": 8, "COMPLEX*16": 16, "COMPLEX*32": 32,
    "LOGICAL*1": 1, "LOGICAL*2": 2, "LOGICAL*4": 4, "LOGICAL*8": 8,
    "LOGICAL*16": 16,
}

# -i8 promotes the bare integer width (and LOGICAL follows it); kinded
# entries and CHARACTER are unchanged.
_I8_R4 = dict(_I4_R4)
_I8_R4.update({"INTEGER": 8, "LOGICAL": 8})


class TestFortranScalarSize:
    @pytest.mark.parametrize(
        "flags,expected",
        [
            (TypeMappingFlags(int_width=4, real_width=4), _I4_R4),
            (TypeMappingFlags(int_width=8, real_width=4), _I8_R4),
        ],
        ids=["i4-r4", "i8-r4"],
    )
    def test_matches_original_common_layout_semantics(self, flags, expected):
        for ftype, size in expected.items():
            assert fortran_scalar_size(ftype, flags) == size, \
                f"{ftype} under -i{flags.int_width}/-r{flags.real_width}: " \
                f"got {fortran_scalar_size(ftype, flags)}, want {size}"

    # ── flag-awareness (the reason bare keys must NOT read _SIZE_MAP) ──

    def test_bare_integer_is_flag_aware(self):
        assert fortran_scalar_size("INTEGER") == 4
        assert fortran_scalar_size("INTEGER", TypeMappingFlags(int_width=8)) == 8

    def test_bare_logical_follows_integer_width(self):
        # Original COMMON-layout rule: a bare LOGICAL member sizes as the
        # integer width, NOT _SIZE_MAP's flag-independent 4.
        assert fortran_scalar_size("LOGICAL") == 4
        assert fortran_scalar_size("LOGICAL", TypeMappingFlags(int_width=8)) == 8

    def test_bare_real_is_flag_aware(self):
        assert fortran_scalar_size("REAL") == 4
        assert fortran_scalar_size("REAL", TypeMappingFlags(real_width=8)) == 8

    def test_bare_complex_doubles_real_width(self):
        assert fortran_scalar_size("COMPLEX") == 8
        assert fortran_scalar_size("COMPLEX", TypeMappingFlags(real_width=8)) == 16

    # ── DOUBLE COMPLEX regression (audit round 12 F7) ─────────────

    def test_double_complex_is_sixteen(self):
        # The drift this refactor deletes: the old local table missed
        # DOUBLE COMPLEX and silently sized it 8 bytes.
        assert fortran_scalar_size("DOUBLE COMPLEX") == 16
        assert fortran_scalar_size("DOUBLE COMPLEX",
                                   TypeMappingFlags(int_width=8)) == 16

    def test_double_precision_is_eight(self):
        for ftype in ("DOUBLE PRECISION", "DOUBLE"):
            assert fortran_scalar_size(ftype) == 8
            assert fortran_scalar_size(ftype,
                                       TypeMappingFlags(int_width=8)) == 8

    # ── CHARACTER lengths ─────────────────────────────────────────

    def test_character_scalar_is_one(self):
        assert fortran_scalar_size("CHARACTER") == 1

    def test_character_n_length(self):
        assert fortran_scalar_size("CHARACTER*3") == 3
        assert fortran_scalar_size("CHARACTER*10") == 10
        assert fortran_scalar_size("character*20") == 20  # case-insensitive

    # ── kinded *N is the TOTAL byte size ─────────────────────────

    def test_kinded_complex_is_total_size_not_component(self):
        # COMPLEX*16 is a 16-byte member (two 8-byte reals) — the regex must
        # return 16, never a component-width 8.
        assert fortran_scalar_size("COMPLEX*16") == 16
        assert fortran_scalar_size("COMPLEX*8") == 8
        assert fortran_scalar_size("INTEGER*8") == 8
        assert fortran_scalar_size("REAL*4") == 4
        assert fortran_scalar_size("LOGICAL*1") == 1

    # ── unknown type strings raise, never silently fall back ──────

    def test_unknown_type_raises(self):
        with pytest.raises(PipelineError):
            fortran_scalar_size("WIBBLE")

    def test_unparsable_character_length_raises(self):
        # CHARACTER*(*) reaches the COMMON layout layer already normalized to
        # a concrete length, so an unparsable length is a genuine error.
        with pytest.raises(PipelineError):
            fortran_scalar_size("CHARACTER*(*)")
