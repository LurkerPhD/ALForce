"""
Unit tests for the reverse C++-name → Fortran-type authority (audit round 17 F-5).

Four consumers had each grown their own hand-written C++-name → Fortran
base/byte-size table and drifted from each other and from
``type_mapping``:

  * ``symbol_collector._cpp_type_to_fort``      — 8-name map, "" otherwise
  * ``common_layout._common_member_vtype``      — a different vocabulary,
    last-resort ``return 'INTEGER'`` (mislabels every unlisted REAL kind)
  * ``common_lowering._get_elem_size``          — a name→bytes chain that is
    unreachable (every type carrying ``.size`` returns before it)
  * ``cray_pointer_resolver._is_integer_cpp_type`` — a copy of
    ``cpp_types.is_integer_cpp_type``, missing f2c_i1/f2c_i16

These tests pin the single authority (``type_mapping.cpp_name_to_fortran_base``)
and the behaviour of each consumer after it delegates there.
"""

import pytest

from src.type_mapping import (
    _BASE_MAP,
    TypeMappingFlags,
    cpp_name_to_fortran_base,
    fortran_scalar_cpp_name,
    fortran_scalar_size,
)
from src.cpp_ir.cpp_types import (
    CppArrayType,
    CppFundamentalType,
    is_integer_cpp_type,
)


# Every C++ fundamental name type_mapping can produce, with the width it
# carries for the flags in the same column.
_FLAGS_I4 = TypeMappingFlags(int_width=4, real_width=4)
_FLAGS_I8 = TypeMappingFlags(int_width=8, real_width=8)

_VOCAB = [
    # (cpp name, size at i4/r4, size at i8/r8)
    ("f2c_i1", 1, 1),
    ("f2c_i2", 2, 2),
    ("f2c_i4", 4, 4),
    ("f2c_i8", 8, 8),
    ("f2c_i16", 16, 16),
    ("f2c_r4", 4, 4),
    ("f2c_r8", 8, 8),
    ("f2c_r16", 16, 16),
    ("f2c_c8", 8, 8),
    ("f2c_c16", 16, 16),
    ("f2c_c32", 32, 32),
    ("f2c_l4", 4, 4),
    ("f2c_l1", 1, 1),
    ("f2c_l2", 2, 2),
    ("f2c_l8", 8, 8),
    ("f2c_l16", 16, 16),
    ("char", 1, 1),
]


class TestReverseAuthorityCoversTheVocabulary:
    """The authority must be total over the names type_mapping produces."""

    def test_every_resolved_base_map_value_has_a_reverse_entry(self):
        """Totality holds over the names the map RESOLVES to.

        The bare-type entries carry a ``{w}`` placeholder that the name
        authority substitutes from the effective width, so the map's raw
        values are not themselves emitted names.  Substituting each width is
        what the vocabulary actually contains.
        """
        # COMPLEX's placeholder is its COMPONENT width, and the resolved
        # spelling is the total size (c8 / c16) — enumerate those explicitly
        # rather than by substitution.
        produced = {"f2c_c8", "f2c_c16"}
        for raw in _BASE_MAP.values():
            if raw == "f2c_c{w}":
                continue
            if "{w}" in raw:
                produced.update(raw.replace("{w}", str(w)) for w in (4, 8))
            else:
                produced.add(raw)
        missing = sorted(n for n in produced
                         if not cpp_name_to_fortran_base(n))
        assert not missing, (
            f"C++ names produced by _BASE_MAP without a reverse Fortran "
            f"base: {missing}")

    @pytest.mark.parametrize("name,i4_size,i8_size", _VOCAB)
    def test_round_trips_to_the_same_cpp_name(self, name, i4_size, i8_size):
        base = cpp_name_to_fortran_base(name)
        assert base, f"no reverse Fortran base for {name!r}"
        assert fortran_scalar_cpp_name(base, _FLAGS_I4) == name

    @pytest.mark.parametrize("name,i4_size,i8_size", _VOCAB)
    def test_round_trips_to_the_same_byte_size(self, name, i4_size, i8_size):
        base = cpp_name_to_fortran_base(name)
        assert fortran_scalar_size(base, _FLAGS_I4) == i4_size
        assert fortran_scalar_size(base, _FLAGS_I8) == i8_size

    def test_unknown_name_is_not_a_fundamental(self):
        for bogus in ("f2c_nope", "", "int", "long", "float", "double",
                      "f2c_l", "f2c_len"):
            assert cpp_name_to_fortran_base(bogus) is None, bogus


class TestSymbolCollectorReverseType:
    """``_cpp_type_to_fort`` delegates to the authority."""

    def test_known_kinds(self):
        from src.passes.symbol_collector import _cpp_type_to_fort

        assert _cpp_type_to_fort(CppFundamentalType("f2c_i4", 4)) == "INTEGER*4"
        assert _cpp_type_to_fort(CppFundamentalType("f2c_i8", 8)) == "INTEGER*8"
        # A default-kind name never reaches here: the generator emits explicit
        # widths, so the reverse map has no bare INTEGER/REAL/LOGICAL entry.
        assert _cpp_type_to_fort(CppFundamentalType("f2c_l4", 4)) == "LOGICAL*4"
        assert _cpp_type_to_fort(CppFundamentalType("f2c_r4", 4)) == "REAL*4"
        # REAL*8, not DOUBLE PRECISION: the two are ONE 8-byte type, so the
        # map names the spelling that also matches COMPLEX*16's components.
        assert _cpp_type_to_fort(CppFundamentalType("f2c_r8", 8)) == "REAL*8"
        assert _cpp_type_to_fort(CppFundamentalType("f2c_c16", 16)) \
            == "COMPLEX*16"
        assert _cpp_type_to_fort(CppFundamentalType("f2c_l1", 1)) == "LOGICAL*1"

    def test_array_unwraps_to_the_element_base(self):
        from src.passes.symbol_collector import _cpp_type_to_fort

        arr = CppArrayType(element_type=CppFundamentalType("f2c_l2", 2),
                           extents=["4"])
        assert _cpp_type_to_fort(arr) == "LOGICAL*2"

    def test_unknown_returns_empty_for_the_or_chain(self):
        from src.passes.symbol_collector import _cpp_type_to_fort

        assert _cpp_type_to_fort(CppFundamentalType("f2c_nope", 4)) == ""


class TestCommonMemberVtype:
    """``_common_member_vtype`` no longer mislabels unlisted kinds."""

    class _Sym:
        def __init__(self, cpp_type=None, fortran_type=""):
            self.cpp_type = cpp_type
            self.fortran_type = fortran_type

    @staticmethod
    def _vtype(cpp_type, fortran_type=""):
        from src.passes.common_layout import CommonLayoutPass
        sym = TestCommonMemberVtype._Sym(cpp_type, fortran_type)
        return CommonLayoutPass._common_member_vtype(sym, "x")

    def test_explicit_fortran_type_still_wins(self):
        assert self._vtype(CppFundamentalType("f2c_r4", 4), "REAL*4") == "REAL*4"

    @pytest.mark.parametrize("name,size,expected", [
        ("f2c_r4", 4, "REAL*4"),
        # ``f2c_r8`` is reached from BOTH ``REAL*8`` and ``DOUBLE PRECISION``
        # (8 bytes each, one type), so the reverse map can only name one of
        # them.  It returns REAL*8, which is the component spelling of
        # COMPLEX*16 — so a REAL*8 scalar and a COMPLEX*16 member's component
        # agree instead of the same type having two Fortran names.
        ("f2c_r8", 8, "REAL*8"),
        ("f2c_r16", 16, "REAL*16"),
        ("f2c_l1", 1, "LOGICAL*1"),
        ("f2c_i16", 16, "INTEGER*16"),
        ("f2c_c32", 32, "COMPLEX*32"),
    ])
    def test_reverse_map_does_not_mislabel(self, name, size, expected):
        # The old last-resort ``return 'INTEGER'`` sized every REAL kind as
        # an integer and named COMPLEX*16 "COMPLEX".
        assert self._vtype(CppFundamentalType(name, size)) == expected

    def test_char_is_character(self):
        assert self._vtype(CppFundamentalType("char", 1)) == "CHARACTER"

    def test_unknown_falls_back_to_the_implicit_rule(self):
        # 'j' → INTEGER, 'x' → REAL by the F77 implicit rule; a bogus C++
        # name must not be force-labelled INTEGER.
        assert self._vtype(CppFundamentalType("f2c_nope", 4)) == "REAL"
        assert self._vtype(CppFundamentalType("f2c_nope", 4)) != "INTEGER"

    def test_kind_encoding_still_appends_from_size(self):
        # Unchanged by F-5: the bare bases stay flag-relative, so a member
        # wider (or narrower) than the flag's default gets its kind
        # appended from the lowered C++ size.
        from src.passes.common_layout import CommonLayoutPass
        sym = TestCommonMemberVtype._Sym(CppFundamentalType("f2c_integer", 8))
        assert CommonLayoutPass._common_member_kind_encoded(
            sym, "INTEGER", _FLAGS_I8) == "INTEGER"
        assert CommonLayoutPass._common_member_kind_encoded(
            sym, "INTEGER", _FLAGS_I4) == "INTEGER*8"
        # A kinded reverse base is already unambiguous — never re-encoded.
        assert CommonLayoutPass._common_member_kind_encoded(
            sym, "INTEGER*8", _FLAGS_I4) == "INTEGER*8"
        assert CommonLayoutPass._common_member_kind_encoded(
            sym, "INTEGER*8", _FLAGS_I8) == "INTEGER*8"


class TestCommonLoweringElemSize:
    """``_get_elem_size`` reads ``.size`` — no name→bytes chain."""

    class _Sym:
        def __init__(self, cpp_type):
            self.cpp_type = cpp_type

    @staticmethod
    def _size(cpp_type):
        from src.passes.common_lowering import CommonLoweringPass
        return CommonLoweringPass._get_elem_size(
            TestCommonLoweringElemSize._Sym(cpp_type), _FLAGS_I4)

    @pytest.mark.parametrize("name,size", [
        ("f2c_i1", 1), ("f2c_i2", 2), ("f2c_i4", 4), ("f2c_i8", 8),
        ("f2c_i16", 16), ("f2c_r4", 4), ("f2c_r8", 8), ("f2c_r16", 16),
        ("f2c_r8", 8), ("f2c_l1", 1), ("f2c_l16", 16),
        ("f2c_c16", 16), ("f2c_c32", 32),
    ])
    def test_uses_the_cpp_type_size(self, name, size):
        assert self._size(CppFundamentalType(name, size)) == size

    def test_array_unwraps_to_the_element_size(self):
        arr = CppArrayType(element_type=CppFundamentalType("f2c_l2", 2),
                           extents=["4"])
        assert self._size(arr) == 2

    def test_no_symbol_falls_back_to_the_integer_width(self):
        from src.passes.common_lowering import CommonLoweringPass
        assert CommonLoweringPass._get_elem_size(None, _FLAGS_I4) == 4


class TestCrayPointerIntegerKinds:
    """A Cray pointer declared with any INTEGER kind is not flagged."""

    @pytest.mark.parametrize("name,size", [
        ("f2c_i1", 1), ("f2c_i2", 2), ("f2c_i4", 4),
        ("f2c_i8", 8), ("f2c_i16", 16),
    ])
    def test_integer_kinds_are_recognized(self, name, size):
        assert is_integer_cpp_type(CppFundamentalType(name, size))
