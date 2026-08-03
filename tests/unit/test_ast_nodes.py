"""
Unit tests for ``src/ast_nodes.py`` — AST node data structures.

Covers the FortranType hierarchy (to_dict/from_dict/from_decl dispatch)
and the Fortran type hierarchy.
"""

import pytest

from src.ast_nodes import (
    FortranType, ScalarType, CharacterType, ArrayType,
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


