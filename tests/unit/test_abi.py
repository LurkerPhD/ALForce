"""
Unit tests for ``src/abi/target.py`` and ``src/abi/mangle.py``.

Covers the ABI name mangling conventions (gfortran/ifort name cases and
suffixes), C++ reserved-keyword escaping, and compiler header macros.
"""

import pytest

from alforce.abi import names
from alforce.abi.target import AbiTarget, DEFAULT_TARGET, CXX_KEYWORDS
from alforce.abi.mangle import safe_ident, compiler_header_macros, unique_suffix


# ── AbiTarget name mangling ─────────────────────────────────────

class TestMangle:
    def test_default_is_gfortran_lower_underscore(self):
        assert AbiTarget().mangle("FOO") == "foo_"

    def test_lower_case_input(self):
        assert AbiTarget().mangle("foo") == "foo_"

    def test_upper_case_convention(self):
        assert AbiTarget(name_case="upper").mangle("foo") == "FOO_"

    def test_preserve_case(self):
        assert AbiTarget(name_case="preserve").mangle("Foo") == "Foo_"

    def test_empty_suffix(self):
        assert AbiTarget(name_suffix="").mangle("FOO") == "foo"

    def test_default_target_suffix(self):
        assert DEFAULT_TARGET.name_suffix == "_"

    def test_default_target_case(self):
        assert DEFAULT_TARGET.name_case == "lower"

    def test_source_symbol_keeps_an_explicit_linker_name(self):
        assert AbiTarget().source_symbol("c_callback") == "c_callback"

    def test_derived_type_escapes_c_library_struct_tag(self):
        assert AbiTarget().derived_type_name("timeval") == "timeval_"

    def test_unique_suffix_skips_occupied_names(self):
        assert unique_suffix("counter", {"counter", "counter_", "counter__"}) == "counter___"


# ── safe_ident / keyword escaping ───────────────────────────────

class TestSafeIdent:
    @pytest.mark.parametrize("keyword", ["class", "int", "return", "new", "static",
                                          "while", "struct", "namespace", "using"])
    def test_cpp_keywords_escaped(self, keyword):
        assert safe_ident(keyword) == keyword + "_"

    @pytest.mark.parametrize("name", ["foo", "x1", "_private", "foo_bar", "mangle_"])
    def test_normal_names_unchanged(self, name):
        assert safe_ident(name) == name

    def test_uppercase_keyword_not_escaped(self):
        # C++ keywords are all lowercase; an uppercase 'Class' is a valid ident
        assert safe_ident("Class") == "Class"


# ── CXX_KEYWORDS table ──────────────────────────────────────────

class TestCxxKeywords:
    def test_table_is_frozen(self):
        assert isinstance(CXX_KEYWORDS, frozenset)

    def test_common_cpp_keywords_present(self):
        for kw in ("class", "int", "void", "return", "delete", "virtual"):
            assert kw in CXX_KEYWORDS

    def test_non_keywords_absent(self):
        assert "foo" not in CXX_KEYWORDS


# ── compiler_header_macros ──────────────────────────────────────

class TestHeaderMacros:
    def test_ifort_macros(self):
        lines = compiler_header_macros("ifort")
        assert "#define F2C_COMPILER_IFORT" in lines
        assert "#define F2C_ABI_IFORT" in lines
        assert "#define F2C_FC_GFORTRAN" not in lines

    def test_gfortran_macros(self):
        lines = compiler_header_macros("gfortran")
        assert "#define F2C_COMPILER_GFORTRAN" in lines
        assert "#define F2C_ABI_GFORTRAN" in lines
        assert "#define F2C_FC_GFORTRAN" in lines

    def test_no_default_width_macros_are_emitted(self):
        """The width macros are gone, in every configuration.

        They re-pointed a "default width" type name at build time
        (f2c_integer → int64_t under -i8).  The generator now resolves each
        bare type against the file's flags and emits the explicit name
        (f2c_i4/f2c_i8), so a generated file compiles the same whatever
        configuration it lands in and there is nothing for a macro to say.
        """
        for iw, rw in ((4, 4), (8, 8), (8, 4), (4, 8)):
            lines = compiler_header_macros("gfortran", iw, rw)
            assert "#define F2C_INTEGER_IS_I8" not in lines
            assert "#define F2C_REAL_IS_DOUBLE" not in lines

    def test_macro_order_ifort(self):
        lines = compiler_header_macros("ifort", 8, 8)
        assert lines.index("#define F2C_COMPILER_IFORT") < \
            lines.index("#define F2C_ABI_IFORT")


@pytest.mark.parametrize(("helper", "symbol"), [
    (names.write_substr_all_fn_name, "f2c::write_substr_all"),
    (names.as_alloc_char_array_fn_name, "f2c::as_alloc_char_array"),
    (names.char_array_desc_fn_name, "f2c::char_array_desc"),
    (names.value_of_fn_name, "f2c::value_of"),
    (names.null_descriptor_slot_fn_name, "f2c::null_descriptor_slot"),
    (names.poly_bind_ptr_section_fn_name, "f2c::poly_bind_ptr_section"),
    (names.range_type_name, "f2c::range"),
    (names.class_move_alloc_fn_name, "f2c::class_move_alloc"),
    (names.class_descriptor_mould_from_poly_fn_name, "f2c::class_desc_mould_from_poly"),
    (names.poly_class_is_fn_name, "f2c::poly_class_is"),
    (names.poly_rank0_sync_fn_name, "f2c::poly_rank0_sync"),
    (names.poly_move_alloc_fn_name, "f2c::poly_move_alloc"),
    (names.poly_array_shaped_fn_name, "f2c::poly_array_shaped"),
    (names.poly_reset_default_fn_name, "f2c::poly_reset_default"),
], ids=lambda value: value.__name__ if callable(value) else None)
def test_runtime_symbols_match_the_cpp_abi(helper, symbol):
    assert helper() == symbol


@pytest.mark.parametrize(("width", "cast", "true", "false"), [
    (4, "static_cast<f2c_i4>", "F2C_TRUE4", "F2C_FALSE4"),
    (8, "static_cast<f2c_i8>", "F2C_TRUE8", "F2C_FALSE8"),
])
def test_integer_casts_and_logical_literals_follow_abi_width(width, cast, true, false):
    assert names.int_cast_type_name(width) == cast
    assert names.logical_literal_name(width, True) == true
    assert names.logical_literal_name(width, False) == false


@pytest.mark.parametrize(("lower", "upper", "expected"), [
    (None, None, "f2c::sec::all"),
    (None, "limit", "f2c::sec::upto(limit)"),
    ("0", None, "f2c::sec::from(0)"),
    ("-2", "limit", "{-2, limit}"),
])
def test_section_argument_distinguishes_explicit_zero_and_omitted_bounds(lower, upper, expected):
    assert names.open_section_arg(lower, upper) == expected


@pytest.mark.parametrize(("size", "expected"), [
    (0, "std::array<char, 1>"),
    (12, "std::array<char, 12>"),
])
def test_raw_byte_buffer_reserves_at_least_one_byte(size, expected):
    assert names.raw_byte_buffer_type_name(size) == expected


def test_hoisted_parameter_name_keeps_matching_names_in_distinct_scopes():
    assert names.hoisted_param_name("first_measure", "length") == "_f2c_pconst_first_measure_length"
    assert names.hoisted_param_name("second_measure", "length") == "_f2c_pconst_second_measure_length"
