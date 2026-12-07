"""
Unit tests for ``src/cpp_ir/nodes.py`` — CppIR statement nodes.

Covers construction, legacy-field auto-conversion (init → init_expr),
and the to_dict / from_dict serialization round-trip.

NOTE on serialization: ``CppStatement.from_dict`` reconstructs the full
object graph — CppStatement children, CppExpression operands, CppType
fields, and auxiliary dataclasses (CppCase, CppElsewhere, CppForallIndex)
are all rebuilt as typed objects, not plain dicts.
"""

from dataclasses import dataclass

import pytest

from alforce.cpp_ir.nodes import (
    CppStatement, CppCompound, CppVarDecl, CppExprStmt, CppReturn,
    CppWhile, CppFor, CppIf, CppGoto, CppContinue, CppBreak, CppLabel,
    CppSwitch, CppCase, CppGlobalVar, CppCommonBlock, CppCommonMember,
    CppLambda, CppWriteStmt, CppReadStmt, CppOpenStmt,
    CppCloseStmt, CppInquireStmt, CppRewindStmt, CppBackspaceStmt,
    CppEndfileStmt, CppWhereStmt, CppElsewhere, CppForallStmt,
    CppForallIndex, CppStructDef, CppStructMember, CppTranslationUnit,
    CppExternBlock, CppFunction, CppParam,
)
from alforce.cpp_ir.expressions import CppLiteral, CppVariableRef
from alforce.cpp_ir.cpp_types import CppFundamentalType


# ── Legacy field auto-conversion ─────────────────────────────────

class TestAutoConversion:
    def test_var_decl_init_to_expr(self):
        d = CppVarDecl(name="x", init="{42}")
        assert d.init is None
        assert isinstance(d.init_expr, CppLiteral)
        assert d.init_expr.value == "{42}"

    def test_var_decl_explicit_expr_kept(self):
        expr = CppLiteral(value="7")
        d = CppVarDecl(name="x", init_expr=expr)
        assert d.init_expr is expr

    def test_expr_stmt_string_to_literal(self):
        e = CppExprStmt(expr_obj="x = 1")
        assert isinstance(e.expr_obj, CppLiteral)
        assert e.expr_obj.value == "x = 1"

    def test_expr_stmt_none_to_empty_literal(self):
        e = CppExprStmt()
        assert isinstance(e.expr_obj, CppLiteral)
        assert e.expr_obj.value == ""

    def test_expr_stmt_typed_kept(self):
        expr = CppVariableRef(name="x")
        e = CppExprStmt(expr_obj=expr)
        assert e.expr_obj is expr

    def test_return_value_to_expr(self):
        r = CppReturn(value="42")
        assert r.value == ""
        assert isinstance(r.value_expr, CppLiteral)
        assert r.value_expr.value == "42"

    def test_return_empty_keeps_bare(self):
        r = CppReturn(value="")
        assert r.value == ""
        assert r.value_expr is None


# ── Serialization ────────────────────────────────────────────────

def _roundtrip(node):
    """Round-trip a CppStatement through to_dict/from_dict."""
    return CppStatement.from_dict(node.to_dict())


def test_statement_serializer_recurses_through_mapping_payloads():
    @dataclass
    class MappedStatement(CppStatement):
        payload: dict

    class LocationReference:
        def to_dict(self):
            return {"file": "unit.f90", "line": 4}

    statement = MappedStatement(payload={
        "optimized": [CppContinue()], "site": LocationReference(), "fallback": None,
    })
    assert statement.to_dict() == {
        "__type__": "MappedStatement",
        "payload": {
            "optimized": [{"__type__": "CppContinue"}],
            "site": {"file": "unit.f90", "line": 4},
            "fallback": None,
        },
    }


def test_lambda_declaration_only_requires_a_recursive_binding():
    with pytest.raises(ValueError, match=r"CppLambda\.declare_only requires is_recursive"):
        CppLambda(name="action", declare_only=True)


class TestSerialization:
    def test_compound_nested_statements(self):
        n = _roundtrip(CppCompound(stmts=[CppContinue(), CppBreak()]))
        assert isinstance(n, CppCompound)
        assert isinstance(n.stmts[0], CppContinue)
        assert isinstance(n.stmts[1], CppBreak)

    def test_var_decl_scalar_fields(self):
        n = _roundtrip(CppVarDecl(name="x", is_static=True))
        assert isinstance(n, CppVarDecl)
        assert n.name == "x"
        assert n.is_static
        assert n.init is None

    def test_var_decl_init_expr_rebuilt(self):
        # init_expr is reconstructed as a typed CppLiteral
        n = _roundtrip(CppVarDecl(name="x", init_expr=CppLiteral(value="1")))
        assert isinstance(n.init_expr, CppLiteral)
        assert n.init_expr.value == "1"

    def test_if_statement_children(self):
        n = _roundtrip(CppIf(cond_obj=CppLiteral(value="c"),
                             then_body=[CppBreak()],
                             else_body=[CppContinue()]))
        assert isinstance(n, CppIf)
        assert isinstance(n.cond_obj, CppLiteral)
        assert isinstance(n.then_body[0], CppBreak)
        assert isinstance(n.else_body[0], CppContinue)

    def test_return_typed(self):
        n = _roundtrip(CppReturn(value_expr=CppLiteral(value="42")))
        assert isinstance(n, CppReturn)
        assert isinstance(n.value_expr, CppLiteral)
        assert n.value_expr.value == "42"

    def test_for_scalar_fields(self):
        n = _roundtrip(CppFor(init="f2c_i4 i = 1", incr="i++",
                              body=[CppContinue()]))
        assert isinstance(n, CppFor)
        assert n.init == "f2c_i4 i = 1"
        assert n.incr == "i++"
        assert isinstance(n.body[0], CppContinue)

    def test_while_statement(self):
        n = _roundtrip(CppWhile(cond_obj=CppVariableRef(name="c")))
        assert isinstance(n, CppWhile)
        assert isinstance(n.cond_obj, CppVariableRef)

    def test_goto_scalar(self):
        n = _roundtrip(CppGoto(label=100))
        assert isinstance(n, CppGoto)
        assert n.label == 100

    def test_label_scalar(self):
        n = _roundtrip(CppLabel(label=10))
        assert isinstance(n, CppLabel)
        assert n.label == 10

    def test_switch_cases_reconstructed(self):
        # CppCase is rebuilt as a typed object now
        n = _roundtrip(CppSwitch(expr_obj=CppVariableRef(name="x"),
                                 cases=[CppCase(value="1", body=[CppBreak()]),
                                        CppCase(value="", is_default=True)]))
        assert isinstance(n, CppSwitch)
        assert isinstance(n.cases[0], CppCase)
        assert n.cases[0].value == "1"
        assert isinstance(n.cases[0].body[0], CppBreak)
        assert n.cases[1].is_default

    def test_write_stmt_items_rebuilt(self):
        n = _roundtrip(CppWriteStmt(unit="6", fmt="*",
                                    items=[CppLiteral(value="1")]))
        assert isinstance(n, CppWriteStmt)
        assert n.unit == "6"
        assert n.fmt == "*"
        assert isinstance(n.items[0], CppLiteral)
        assert n.items[0].value == "1"

    def test_read_stmt_scalar_fields(self):
        n = _roundtrip(CppReadStmt(unit="5", end_label=99, iostat_var="ios"))
        assert isinstance(n, CppReadStmt)
        assert n.end_label == 99
        assert n.iostat_var == "ios"

    def test_open_stmt_scalar(self):
        n = _roundtrip(CppOpenStmt(unit="10", file='"f.txt"', status='"old"'))
        assert isinstance(n, CppOpenStmt)
        assert n.file == '"f.txt"'
        assert n.status == '"old"'

    def test_close_stmt(self):
        n = _roundtrip(CppCloseStmt(unit="10", status='"delete"'))
        assert isinstance(n, CppCloseStmt)
        assert n.status == '"delete"'

    def test_inquire_stmt(self):
        n = _roundtrip(CppInquireStmt(unit="10", exist_var="ex"))
        assert isinstance(n, CppInquireStmt)
        assert n.exist_var == "ex"

    def test_rewind_backspace_endfile(self):
        for cls in (CppRewindStmt, CppBackspaceStmt, CppEndfileStmt):
            n = _roundtrip(cls(unit="10"))
            assert isinstance(n, cls)
            assert n.unit == "10"

    def test_where_stmt_elsewhere_reconstructed(self):
        n = _roundtrip(CppWhereStmt(loop_bound="5", mask_var="m",
                                    body=[CppContinue()],
                                    elsewhere=[CppElsewhere(body=[CppBreak()])]))
        assert isinstance(n, CppWhereStmt)
        assert isinstance(n.elsewhere[0], CppElsewhere)
        assert isinstance(n.elsewhere[0].body[0], CppBreak)

    def test_forall_indices_reconstructed(self):
        n = _roundtrip(CppForallStmt(indices=[CppForallIndex(var="i", start="1", end="10")]))
        assert isinstance(n, CppForallStmt)
        assert isinstance(n.indices[0], CppForallIndex)
        assert n.indices[0].end == "10"

    def test_unknown_type_falls_back_to_dict(self):
        data = {"__type__": "DoesNotExist", "x": 1}
        result = CppStatement.from_dict(data)
        assert isinstance(result, dict)


# ── Non-CppStatement nodes (direct _dataclass helpers) ───────────

class TestNonStatementNodes:
    def test_global_var_to_dict_via_helper(self):
        from alforce.cpp_ir.nodes import _dataclass_to_dict
        d = _dataclass_to_dict(CppGlobalVar(name="g", is_extern=True))
        assert d["__type__"] == "CppGlobalVar"
        assert d["name"] == "g"

    def test_function_fields(self):
        f = CppFunction(name="foo_", return_type=CppFundamentalType("void", 0),
                        params=[CppParam(name="a", is_void_ptr=True)],
                        body=[CppContinue()])
        assert f.name == "foo_"
        assert f.return_type.name == "void"
        assert f.params[0].is_void_ptr
        assert isinstance(f.body[0], CppContinue)

    def test_translation_unit_fields(self):
        tu = CppTranslationUnit(source_path="t.f", header_name="t.h",
                                includes=['"common.h"'],
                                global_vars=[CppGlobalVar(name="g")])
        assert tu.source_path == "t.f"
        assert tu.includes == ['"common.h"']
        assert len(tu.global_vars) == 1

    def test_extern_block(self):
        f = CppFunction(name="f_")
        eb = CppExternBlock(functions=[f])
        assert eb.functions[0].name == "f_"

    def test_struct_def_members(self):
        s = CppStructDef(name="Point", members=[
            CppStructMember(name="x", type=CppFundamentalType("f2c_r4", 4)),
            CppStructMember(name="y", type=CppFundamentalType("f2c_r4", 4)),
        ])
        assert len(s.members) == 2
        assert s.members[1].name == "y"

    def test_struct_member_default_type(self):
        m = CppStructMember(name="x")
        assert m.type.name == "f2c_i4"

    def test_common_block_fields(self):
        cb = CppCommonBlock(name="blk", size=8,
                            members=[CppCommonMember(name="x", offset=0)])
        assert cb.size == 8
        assert cb.members[0].offset == 0
