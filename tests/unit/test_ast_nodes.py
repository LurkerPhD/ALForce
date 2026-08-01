"""
Unit tests for ``src/ast_nodes.py`` — AST node data structures.

Covers the FortranType hierarchy (to_dict/from_dict/from_decl dispatch)
and the ScopeStack scope-isolation semantics.
"""

import pytest

from src.ast_nodes import (
    ScopeStack, FortranType, ScalarType, CharacterType, ArrayType,
    DerivedType,
)


# ── FortranType serialization ───────────────────────────────────

class TestFortranTypeToDict:
    def test_base_fields(self):
        d = FortranType(base="REAL", kind=4).to_dict()
        assert d["base"] == "REAL"
        assert d["kind"] == 4
        assert d["__type__"] == "FortranType"

    def test_scalar_to_dict(self):
        d = ScalarType(base="INTEGER", kind=8).to_dict()
        assert d["__type__"] == "ScalarType"

    def test_character_to_dict(self):
        d = CharacterType(base="CHARACTER", length=10).to_dict()
        assert d["__type__"] == "CharacterType"
        assert d["length"] == 10


class TestFortranTypeFromDict:
    def test_scalar_dispatch(self):
        ft = FortranType.from_dict({"__type__": "ScalarType", "base": "REAL", "kind": 8})
        assert isinstance(ft, ScalarType)
        assert ft.base == "REAL"
        assert ft.kind == 8

    def test_character_dispatch(self):
        ft = FortranType.from_dict({"__type__": "CharacterType", "base": "CHARACTER", "length": 5})
        assert isinstance(ft, CharacterType)
        assert ft.length == 5

    def test_unknown_type_falls_back_to_base(self):
        ft = FortranType.from_dict({"base": "REAL"})
        assert isinstance(ft, FortranType)

    def test_array_dispatch_with_element(self):
        d = {
            "__type__": "ArrayType",
            "base": "REAL",
            "is_array": True,
            "dimensions": [[1, 10]],
            "element_type": {"__type__": "ScalarType", "base": "REAL"},
        }
        ft = FortranType.from_dict(d)
        assert isinstance(ft, ArrayType)
        assert isinstance(ft.element_type, ScalarType)
        assert ft.dimensions == [[1, 10]]


class TestFortranTypeFromDecl:
    def test_character(self):
        ft = FortranType.from_decl("CHARACTER", kind=0, length=8)
        assert isinstance(ft, CharacterType)
        assert ft.length == 8

    def test_derived(self):
        ft = FortranType.from_decl("TYPE(FOO)", kind=0, length=0)
        assert isinstance(ft, DerivedType)

    def test_array_wraps_element(self):
        ft = FortranType.from_decl("REAL", kind=0, length=0, dimension=[10])
        assert isinstance(ft, ArrayType)
        assert isinstance(ft.element_type, ScalarType)
        assert ft.element_type.base == "REAL"
        assert ft.is_array

    def test_scalar(self):
        ft = FortranType.from_decl("INTEGER", kind=4, length=0)
        assert isinstance(ft, ScalarType)
        assert ft.base == "INTEGER"
        assert ft.kind == 4

    def test_lowercase_uppercased(self):
        ft = FortranType.from_decl("real", kind=0, length=0)
        assert ft.base == "REAL"


# ── ArrayType invariants ────────────────────────────────────────

class TestArrayTypeInvariants:
    def test_is_array_forced_true(self):
        ft = ArrayType(base="REAL", dimensions=[[1, 5]])
        assert ft.is_array

    def test_element_type_default(self):
        ft = ArrayType(base="REAL")
        assert isinstance(ft.element_type, FortranType)


# ── ScopeStack ──────────────────────────────────────────────────

class TestScopeStack:
    def test_current_is_innermost(self):
        ss = ScopeStack()
        assert ss.current == {}
        ss.enter()
        ss["x"] = "f2c_real"
        assert ss.current == {"x": "f2c_real"}
        ss.exit()
        assert ss.current == {}

    def test_get_searches_outer_scopes(self):
        ss = ScopeStack()
        ss["x"] = "f2c_integer"
        ss.enter()
        assert ss.get("x") == "f2c_integer"

    def test_get_default(self):
        ss = ScopeStack()
        assert ss.get("missing", "default") == "default"
        assert ss.get("missing") == ""

    def test_getitem_raises_for_missing(self):
        ss = ScopeStack()
        with pytest.raises(KeyError):
            ss["missing"]

    def test_inner_shadows_outer(self):
        ss = ScopeStack()
        ss["x"] = "f2c_integer"
        ss.enter()
        ss["x"] = "f2c_real"
        assert ss["x"] == "f2c_real"
        ss.exit()
        assert ss["x"] == "f2c_integer"

    def test_contains(self):
        ss = ScopeStack()
        ss["x"] = "f2c_real"
        ss.enter()
        assert "x" in ss
        assert "y" not in ss

    def test_update_current(self):
        ss = ScopeStack()
        ss.update({"a": "f2c_real", "b": "f2c_integer"})
        assert ss["a"] == "f2c_real"
        assert ss["b"] == "f2c_integer"

    def test_copy_merges_scopes(self):
        ss = ScopeStack()
        ss["a"] = "f2c_real"
        ss.enter()
        ss["b"] = "f2c_integer"
        merged = ss.copy()
        assert merged["a"] == "f2c_real"
        assert merged["b"] == "f2c_integer"

    def test_externals(self):
        ss = ScopeStack()
        ss.set_external("g", "f2c_double")
        assert ss["g"] == "f2c_double"
        ss.set_externals({"h": "f2c_real"})
        assert ss["h"] == "f2c_real"

    def test_items_current_only(self):
        ss = ScopeStack()
        ss["a"] = "f2c_real"
        ss.enter()
        ss["b"] = "f2c_integer"
        items = dict(ss.items())
        assert "a" not in items
        assert "b" in items

    def test_exit_returns_popped(self):
        ss = ScopeStack()
        ss.enter()
        ss["x"] = "f2c_real"
        popped = ss.exit()
        assert popped == {"x": "f2c_real"}
