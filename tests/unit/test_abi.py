"""
Unit tests for ``src/abi/target.py`` and ``src/abi/mangle.py``.

Covers the ABI name mangling conventions (gfortran/ifort name cases and
suffixes), C++ reserved-keyword escaping, and compiler header macros.
"""

import pytest

from src.abi.target import AbiTarget, DEFAULT_TARGET, CXX_KEYWORDS
from src.abi.mangle import safe_ident, compiler_header_macros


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
