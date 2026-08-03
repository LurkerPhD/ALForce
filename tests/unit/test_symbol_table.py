"""
Unit tests for ``src/symbol_table.py`` — program-unit scoped symbol table.

Covers scope enter/exit, innermost-first lookup, cross-unit isolation
(same-named variables in unrelated units must not pollute each other),
the dict protocol, and the semantic query methods.
"""

import pytest

from src.symbol_table import ScopedSymbolTable
from src.hir.nodes import HirSymbol
from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType


def _sym(name, **kw):
    return HirSymbol(name=name.lower(), cpp_name=name.lower(), **kw)


class TestScopedSymbolTableBasics:
    def test_empty_lookup(self):
        st = ScopedSymbolTable()
        assert st.lookup("x") is None
        assert st.get("x") is None

    def test_declare_global_and_lookup(self):
        st = ScopedSymbolTable()
        st.declare_global("foo", _sym("foo"))
        assert st.lookup("foo").name == "foo"
        assert st.lookup_global("foo") is not None

    def test_declare_current_and_lookup(self):
        st = ScopedSymbolTable()
        st.enter_scope("sub1")
        st.declare_current("x", _sym("x"))
        assert st.lookup("x").name == "x"
        st.exit_scope()
        # After exiting the unit scope, the local is gone
        assert st.lookup("x") is None

    def test_set_current_unit_switch(self):
        st = ScopedSymbolTable()
        st.enter_scope("sub1")
        st.declare_current("x", _sym("x"))
        st.enter_scope("sub2")
        st.declare_current("x", _sym("x"))
        st.set_current_unit("sub1")
        assert st.lookup("x") is not None
        st.set_current_unit("sub2")
        assert st.lookup("x") is not None


class TestScopeIsolation:
    """Same-named variables in unrelated units must not pollute each other."""

    def test_scalar_dummy_not_polluted_by_other_unit_array(self):
        # Regress the scope_nested failure: unit TOP declares a scalar dummy
        # `n`; unit POLLUTER declares `integer n(7)`.  Looking up `n` from
        # TOP must yield TOP's scalar symbol, never POLLUTER's array.
        st = ScopedSymbolTable()
        st.enter_scope("top")
        st.declare_current("n", _sym("n"))                       # scalar dummy
        st.enter_scope("polluter")
        st.declare_current("n", _sym("n", is_array=True,          # array local
                                      dimensions=[]))
        st.set_current_unit("top")
        assert st.lookup("n").is_array is False
        st.set_current_unit("polluter")
        assert st.lookup("n").is_array is True

    def test_global_entity_visible_from_unit(self):
        st = ScopedSymbolTable()
        st.declare_global("cb_x", _sym("cb_x", is_common=True))
        st.enter_scope("sub")
        assert st.lookup("cb_x").is_common is True

    def test_unit_local_shadows_global(self):
        st = ScopedSymbolTable()
        st.declare_global("x", _sym("x"))
        st.enter_scope("sub")
        st.declare_current("x", _sym("x", is_array=True))
        st.set_current_unit("sub")
        assert st.lookup("x").is_array is True
        st.set_current_unit(None)
        assert st.lookup("x").is_array is False


class TestDictProtocol:
    def _table(self):
        st = ScopedSymbolTable()
        st.enter_scope("sub")
        st.declare_current("x", _sym("x"))
        st.declare_global("g", _sym("g"))
        st.set_current_unit("sub")
        return st

    def test_get(self):
        st = self._table()
        assert st.get("x") is not None
        assert st.get("g") is not None
        assert st.get("missing") is None
        assert st.get("missing", "d") == "d"

    def test_getitem_and_contains(self):
        st = self._table()
        assert "x" in st
        assert "g" in st
        assert "missing" not in st
        assert st["x"] is not None
        with pytest.raises(KeyError):
            st["missing"]

    def test_items_and_len(self):
        st = self._table()
        names = {k for k, _ in st.items()}
        assert "x" in names and "g" in names
        assert len(st) == len(names)

    def test_setitem_writes_current_scope(self):
        st = ScopedSymbolTable()
        st.enter_scope("sub")
        st["y"] = _sym("y")
        st.set_current_unit("sub")
        assert st.lookup("y") is not None
        st.exit_scope()
        assert st.lookup("y") is None


class TestSemanticQueries:
    def test_is_save(self):
        st = ScopedSymbolTable()
        st.enter_scope("sub")
        st.declare_current("x", _sym("x", is_save=True))
        st.declare_current("y", _sym("y"))
        st.set_current_unit("sub")
        assert st.is_save("x") is True
        assert st.is_save("y") is False

    def test_is_common_member(self):
        st = ScopedSymbolTable()
        st.declare_global("cb", _sym("cb", is_common=True))
        assert st.is_common_member("cb") is True

    def test_is_intrinsic(self):
        st = ScopedSymbolTable()
        assert st.is_intrinsic("sin") is True
        assert st.is_intrinsic("not_an_intrinsic") is False

    def test_is_function(self):
        st = ScopedSymbolTable()
        st.register_function("mysub")
        assert st.is_function("mysub") is True
        assert st.is_function("not_a_function") is False

    def test_resolve_type(self):
        st = ScopedSymbolTable()
        st.enter_scope("sub")
        st.declare_current("i", _sym("i", cpp_type=CppFundamentalType("f2c_integer", 4)))
        st.set_current_unit("sub")
        ct = st.resolve_type("i")
        assert ct is not None and getattr(ct, "name", "") == "f2c_integer"

    def test_flat_fallback_when_no_current_unit(self):
        # Read sites that never set a current unit still see the merged view
        st = ScopedSymbolTable()
        st.enter_scope("sub")
        st.declare_current("x", _sym("x"))
        st.set_current_unit(None)
        assert st.get("x") is not None  # flat fallback keeps old behaviour
