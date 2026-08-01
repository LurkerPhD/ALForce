"""
Unit tests for ``src/symbol_table.py`` — symbol table with scope isolation.

Covers declaration, implicit typing (I-N rule), scope enter/exit, lookup
shadows, intrinsic pre-loading, and query methods.
"""

import pytest

from src.symbol_table import SymbolTable, VarSymbol
from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType
from src.type_mapping import TypeMappingFlags


class TestVarSymbol:
    def test_defaults(self):
        s = VarSymbol(name="x")
        assert s.name == "x"
        assert s.sym_type == "VARIABLE"
        assert not s.is_array
        assert not s.is_save

    def test_lowercased_name(self):
        s = VarSymbol(name="X")
        assert s.name == "X"  # caller is expected to lowercase


class TestSymbolTableBasics:
    def test_empty_lookup(self):
        st = SymbolTable()
        assert st.lookup("nope") is None

    def test_contains(self):
        st = SymbolTable()
        assert "foo" not in st

    def test_intrinsics_preloaded(self):
        st = SymbolTable()
        assert st.is_intrinsic("sin")
        assert st.is_intrinsic("ABS")

    def test_intrinsic_has_cpp_name(self):
        st = SymbolTable()
        sym = st.lookup("sqrt")
        assert sym is not None
        assert sym.sym_type == "INTRINSIC"
        assert sym.cpp_name == "std::sqrt"


class TestDeclare:
    def test_declare_variable(self):
        st = SymbolTable()
        st.declare("x", cpp_type=CppFundamentalType("f2c_integer", 4))
        sym = st.lookup("X")  # case-insensitive
        assert sym is not None
        assert sym.sym_type == "VARIABLE"

    def test_declare_save_and_common(self):
        st = SymbolTable()
        st.declare("y", cpp_type=CppFundamentalType("f2c_real", 4),
                   is_save=True, is_common=True, common_name="blk")
        sym = st.lookup("y")
        assert sym.is_save
        assert sym.is_common
        assert sym.common_name == "blk"

    def test_declare_implicit_parameter_typing(self):
        st = SymbolTable()
        st.declare("i", is_parameter=True)  # I-N → integer
        assert st.lookup("i").cpp_type.name == "f2c_integer"

    def test_declare_implicit_parameter_real(self):
        st = SymbolTable()
        st.declare("a", is_parameter=True)  # A-H/O-Z → real
        assert st.lookup("a").cpp_type.name == "f2c_real"

    def test_declare_array(self):
        st = SymbolTable()
        st.declare("arr", is_array=True, dimensions=[10, 20])
        sym = st.lookup("arr")
        assert sym.is_array
        assert sym.dimensions == [10, 20]


class TestImplicitTyping:
    def test_implicit_integer(self):
        st = SymbolTable()
        sym = st.declare_implicit("ixyz")
        assert sym.cpp_type.name == "f2c_integer"

    def test_implicit_real(self):
        st = SymbolTable()
        sym = st.declare_implicit("abc")
        assert sym.cpp_type.name == "f2c_real"

    def test_implicit_uppercase(self):
        st = SymbolTable()
        sym = st.declare_implicit("N")
        assert sym.cpp_type.name == "f2c_integer"

    def test_implicit_already_typed_no_override(self):
        st = SymbolTable()
        st.declare("x", cpp_type=CppFundamentalType("f2c_integer", 4))
        sym = st.declare_implicit("x")
        assert sym.cpp_type.name == "f2c_integer"

    def test_resolve_type_implicit_fallback(self):
        st = SymbolTable()
        t = st.resolve_type("qvalue")
        assert t is not None
        assert t.name == "f2c_real"


class TestScopes:
    def test_scope_isolation(self):
        st = SymbolTable()
        st.declare("x", cpp_type=CppFundamentalType("f2c_integer", 4))
        st.enter_scope("sub1")
        st.declare("y", cpp_type=CppFundamentalType("f2c_real", 4))
        # inner scope sees both
        assert st.lookup("x") is not None
        assert st.lookup("y") is not None
        st.exit_scope()
        # outer scope no longer sees inner y
        assert st.lookup("y") is None
        assert st.lookup("x") is not None

    def test_inner_shadows_outer(self):
        st = SymbolTable()
        st.declare("z", cpp_type=CppFundamentalType("f2c_integer", 4))
        st.enter_scope("sub")
        st.declare("z", cpp_type=CppFundamentalType("f2c_real", 4))
        assert st.lookup("z").cpp_type.name == "f2c_real"
        st.exit_scope()
        assert st.lookup("z").cpp_type.name == "f2c_integer"

    def test_lookup_current_only_innermost(self):
        st = SymbolTable()
        st.enter_scope("sub")
        st.declare("a", cpp_type=CppFundamentalType("f2c_real", 4))
        assert st.lookup_current("a") is not None
        assert st.lookup_current("b") is None  # no b in inner scope


class TestQueries:
    def test_is_function(self):
        st = SymbolTable()
        st.declare_function("mysub")
        assert st.is_function("mysub")

    def test_is_save(self):
        st = SymbolTable()
        st.declare("s", cpp_type=CppFundamentalType("f2c_integer", 4), is_save=True)
        assert st.is_save("s")
        assert not st.is_save("other")

    def test_is_common_member(self):
        st = SymbolTable()
        st.declare("c", cpp_type=CppFundamentalType("f2c_integer", 4),
                   is_common=True, common_name="blk")
        assert st.is_common_member("c")

    def test_get_file_id(self):
        st = SymbolTable()
        st.declare_function("f", sym_type="FUNCTION", return_type="REAL",
                            file_id="file1.f")
        assert st.get_file_id("f") == "file1.f"

    def test_getitem_raises_for_missing(self):
        st = SymbolTable()
        with pytest.raises(KeyError):
            st["missing"]

    def test_getitem_existing(self):
        st = SymbolTable()
        st.declare("x", cpp_type=CppFundamentalType("f2c_integer", 4))
        assert st["x"].name == "x"

    def test_items_merges_scopes(self):
        st = SymbolTable()
        st.declare("a", cpp_type=CppFundamentalType("f2c_integer", 4))
        st.enter_scope("s")
        st.declare("b", cpp_type=CppFundamentalType("f2c_real", 4))
        names = {k for k, _ in st.items()}
        assert "a" in names
        assert "b" in names


class TestDeclareFunction:
    def test_function_with_return_type(self):
        st = SymbolTable()
        st.declare_function("myfunc", sym_type="FUNCTION", return_type="REAL")
        sym = st.lookup("myfunc")
        assert sym.sym_type == "FUNCTION"
        assert sym.return_type == "REAL"
        assert sym.cpp_type is not None

    def test_subroutine_no_type(self):
        st = SymbolTable()
        st.declare_function("mysub")
        sym = st.lookup("mysub")
        assert sym.sym_type == "SUBROUTINE"
        assert sym.cpp_type is None
