"""
Unit tests for ``src/hir/serialize.py`` — HIR dict serialization.

``hir_to_dict`` is used for debug snapshots; ``hir_from_dict`` is an
intentional minimal stub (HIR is never deserialized in production).
Tests assert the documented behavior of both.
"""

import pytest

from src.hir.nodes import (
    HirUnit, HirUnitKind, HirAssignment, HirLiteral, HirBinaryOp,
    HirVariable, HirCall, HirIf, HirDoLoop, HirReturn, HirStop,
    HirArrayRef,
)
from src.hir.serialize import hir_to_dict, hir_from_dict


class TestHirToDict:
    def test_none(self):
        assert hir_to_dict(None) is None

    def test_list(self):
        d = hir_to_dict([HirLiteral(value="1")])
        assert isinstance(d, list)
        assert d[0]["__type__"] == "HirLiteral"
        assert d[0]["value"] == "1"

    def test_plain_value_passthrough(self):
        assert hir_to_dict("x") == "x"
        assert hir_to_dict(42) == 42

    def test_unit_has_type_key(self):
        d = hir_to_dict(HirUnit(name="test"))
        assert d["__type__"] == "HirUnit"
        assert d["name"] == "test"

    def test_unit_kind_is_enum_name(self):
        d = hir_to_dict(HirUnit(name="test", kind=HirUnitKind.SUBROUTINE))
        assert d["kind"] == "SUBROUTINE"

    def test_assignment_nested_nodes(self):
        a = HirAssignment(target=HirVariable(name="x"),
                          value=HirLiteral(value="1"))
        d = hir_to_dict(a)
        assert d["__type__"] == "HirAssignment"
        assert d["target"]["__type__"] == "HirVariable"
        assert d["target"]["name"] == "x"
        assert d["value"]["value"] == "1"

    def test_binary_op_children(self):
        b = HirBinaryOp(left=HirVariable(name="a"), op="+",
                        right=HirVariable(name="b"))
        d = hir_to_dict(b)
        assert d["op"] == "+"
        assert d["left"]["name"] == "a"
        assert d["right"]["name"] == "b"

    def test_array_ref_indices(self):
        ar = HirArrayRef(name="arr", indices=[HirLiteral(value="1")])
        d = hir_to_dict(ar)
        assert d["indices"][0]["value"] == "1"

    def test_do_loop_body(self):
        dl = HirDoLoop(body=[HirReturn()])
        d = hir_to_dict(dl)
        assert d["body"][0]["__type__"] == "HirReturn"

    def test_call_args(self):
        c = HirCall(name="sub", args=[HirVariable(name="a")])
        d = hir_to_dict(c)
        assert d["args"][0]["name"] == "a"


class TestHirFromDictStub:
    def test_returns_dict_unchanged(self):
        d = {"__type__": "HirUnit", "name": "x"}
        assert hir_from_dict(d) is d

    def test_plain_value_passthrough(self):
        assert hir_from_dict("x") == "x"
        assert hir_from_dict(None) is None


class TestRoundTripThroughJson:
    def test_json_serializable(self):
        import json
        unit = HirUnit(name="test", kind=HirUnitKind.SUBROUTINE,
                       body=[HirAssignment(target=HirVariable(name="x"),
                                           value=HirLiteral(value="1"))])
        d = hir_to_dict(unit)
        # must round-trip through JSON (all values JSON-compatible)
        s = json.dumps(d)
        assert "HirUnit" in s
        assert "HirAssignment" in s
