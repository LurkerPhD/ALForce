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
        st.set_current_unit(None)
        # After clearing the current unit, the local is not globally visible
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

    def test_global_entity_not_visible_from_unit(self):
        # A cross-unit COMMON member must NOT satisfy a unit-local name
        # (scope pollution: a local variable sharing the name would be typed
        # or bound by the global member).  The merged view is available only
        # through the explicit lookup_flat()/lookup_global().
        st = ScopedSymbolTable()
        st.declare_global("cb_x", _sym("cb_x", is_common=True))
        st.enter_scope("sub")
        assert st.lookup("cb_x") is None
        assert st.lookup_global("cb_x").is_common is True
        assert st.lookup_flat("cb_x").is_common is True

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
        assert st.get("x") is not None          # unit-local resolves
        assert st.get("g") is not None          # non-COMMON global visible
        st.declare_global("cm", _sym("cm", is_common=True))
        assert st.get("cm") is None             # COMMON global hidden from unit
        assert st.lookup_global("cm") is not None
        assert st.get("missing") is None
        assert st.get("missing", "d") == "d"

    def test_getitem_and_contains(self):
        st = self._table()
        assert "x" in st
        assert "g" in st                        # non-COMMON global visible
        st.declare_global("cm", _sym("cm", is_common=True))
        assert "cm" not in st                   # COMMON global hidden from unit
        assert st.lookup_flat("cm") is not None
        assert "missing" not in st
        assert st["x"] is not None
        with pytest.raises(KeyError):
            st["missing"]

    def test_items_and_len(self):
        st = self._table()
        names = {k for k, _ in st.items()}
        assert "x" in names and "g" in names
        assert len(st) == len(names)

    def test_bool_does_not_rebuild_merged_view(self, monkeypatch):
        """Truthiness must not rebuild the O(n) merged view.

        Guards the hot pattern ``sym = gs.lookup(n) if gs else None`` used at
        every CALL/function-reference site in lowering and cross-file passes.
        If truthiness routes through ``__len__`` -> ``_merged()``, a large
        project (thousands of units) degrades to quadratic time (regression
        from commit 39fff565 removing ``__bool__``: 30 files 0.19s in
        ``_merged`` -> 300 files 69s).
        """
        st = ScopedSymbolTable()
        for i in range(100):
            st.enter_scope(f"u{i}")
            st.declare_current(f"v{i}", _sym(f"v{i}"))

        def _boom():
            raise AssertionError(
                "_merged() must not run for a truthiness check")

        monkeypatch.setattr(st, "_merged", _boom)
        assert bool(st) is True
        assert st                        # plain truthiness in a condition
        assert (st or "fallback") is st  # ``gs or {}``-style consumer guard

    def test_setitem_writes_current_scope(self):
        st = ScopedSymbolTable()
        st.enter_scope("sub")
        st["y"] = _sym("y")
        st.set_current_unit("sub")
        assert st.lookup("y") is not None
        st.set_current_unit(None)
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

    def test_is_intrinsic(self):
        st = ScopedSymbolTable()
        assert st.is_intrinsic("sin") is True
        assert st.is_intrinsic("not_an_intrinsic") is False

    def test_is_function(self):
        st = ScopedSymbolTable()
        st.register_function("mysub")
        assert st.is_function("mysub") is True
        assert st.is_function("not_a_function") is False

    def test_no_cross_unit_get_fallback(self):
        # get() must NOT resolve names from other units' local scopes — the
        # scope-pollution vector (AUDIT 发现 3).  With no current unit it
        # resolves only the global scope; cross-unit structural reads must go
        # through the explicit lookup_flat()/lookup_global().
        st = ScopedSymbolTable()
        st.enter_scope("sub")
        st.declare_current("x", _sym("x"))
        st.declare_current("cm", _sym("cm", is_common=True))
        st.enter_scope("other")
        st.declare_current("x", _sym("x2"))
        st.set_current_unit(None)
        assert st.get("x") is None            # another unit's local is hidden
        assert st.get("cm") is None           # COMMON member hidden too
        assert st.lookup_flat("x") is not None  # explicit cross-unit read
        assert st.lookup_flat("cm") is not None
