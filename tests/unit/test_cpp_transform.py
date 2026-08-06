"""
Unit tests for ``src/cpp_ir/transform.py`` — CppIR pure transformations.

Covers string-concat folding, var-decl removal/dedup, insertion position,
text pattern matchers, DATA init application, and ASSIGN tracking.
"""

import pytest

from src.cpp_ir.transform import (
    constant_fold_string_concat, remove_cpp_var_decls,
    find_var_decl_insert_pos, dedup_stmt_by_text, match_loc_assignment,
    match_malloc_call, match_any_assignment,
    match_reinterpret_to_data, match_equiv_assignment,
    dedup_cpp_var_decls, apply_data_inits, insert_assign_tracking_var,
)
from src.cpp_ir.expressions import (
    CppStringLiteral, CppBinaryOp, CppVariableRef, CppLiteral,
    CppFunctionCall, CppDataRef, CppReinterpretCast, CppArrayRef,
    CppFortranArrayRef, CppDeref, CppPtrAdd,
)
from src.cpp_ir.nodes import (
    CppVarDecl, CppExprStmt, CppCompound, CppFor, CppWhile, CppIf,
    CppContinue,
)
from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType


def _int32():
    return CppFundamentalType("f2c_integer", 4)


# ── constant_fold_string_concat ─────────────────────────────────

class TestStringConcat:
    def test_both_literals_fold(self):
        result = constant_fold_string_concat(
            CppStringLiteral(value='"Open"'), CppStringLiteral(value='"AI"'), "//")
        assert isinstance(result, CppStringLiteral)
        assert result.value == '"OpenAI"'

    def test_not_concat_returns_none(self):
        assert constant_fold_string_concat(
            CppStringLiteral(value='"a"'), CppStringLiteral(value='"b"'), "+") is None

    def test_left_string_right_var_wraps_left(self):
        result = constant_fold_string_concat(
            CppStringLiteral(value='"a"'), CppVariableRef(name="x"), "//")
        assert isinstance(result, CppBinaryOp)
        assert isinstance(result.left, CppFunctionCall)
        assert result.left.name == "std::string"
        assert result.right is not None

    def test_right_string_wraps_right(self):
        result = constant_fold_string_concat(
            CppVariableRef(name="x"), CppStringLiteral(value='"b"'), "//")
        assert isinstance(result.left, CppVariableRef)
        assert isinstance(result.right, CppFunctionCall)
        assert result.right.name == "std::string"

    def test_no_strings_returns_none(self):
        result = constant_fold_string_concat(
            CppVariableRef(name="a"), CppVariableRef(name="b"), "//")
        assert result is None


# ── remove_cpp_var_decls ────────────────────────────────────────

class TestRemoveVarDecls:
    def test_remove_by_name(self):
        body = [CppVarDecl(name="x"), CppVarDecl(name="y"), CppContinue()]
        result = remove_cpp_var_decls(body, {"x"})
        assert len(result) == 2
        assert result[0].name == "y"

    def test_case_insensitive(self):
        body = [CppVarDecl(name="X")]
        assert remove_cpp_var_decls(body, {"x"}) == []

    def test_keeps_non_matching(self):
        body = [CppVarDecl(name="x"), CppContinue()]
        result = remove_cpp_var_decls(body, {"z"})
        assert len(result) == 2


# ── find_var_decl_insert_pos ────────────────────────────────────

class TestFindInsertPos:
    def test_stops_at_first_non_decl(self):
        body = [CppVarDecl(name="a"), CppVarDecl(name="b"), CppContinue(),
                CppVarDecl(name="c")]
        assert find_var_decl_insert_pos(body) == 2

    def test_all_decls(self):
        body = [CppVarDecl(name="a"), CppVarDecl(name="b")]
        assert find_var_decl_insert_pos(body) == 2

    def test_empty(self):
        assert find_var_decl_insert_pos([]) == 0


# ── dedup_stmt_by_text ──────────────────────────────────────────

class TestDedupStmt:
    def test_found(self):
        # A CppVarDecl with the exact name counts as a duplicate.
        stmts = [CppVarDecl(name="buf", type=CppFundamentalType("char", 1))]
        assert dedup_stmt_by_text(stmts, "buf")

    def test_name_in_expr_is_not_declaration(self):
        # The name appearing inside an expression (e.g. a rendered buffer
        # access) is NOT a declaration — structured match, no repr
        # substring (audit finding 21).
        stmts = [CppExprStmt(expr_obj=CppLiteral(value="buf[0] = x"))]
        assert not dedup_stmt_by_text(stmts, "buf")

    def test_not_found(self):
        stmts = [CppExprStmt(expr_obj=CppLiteral(value="other"))]
        assert not dedup_stmt_by_text(stmts, "buf")


# ── CppIR structured pattern matchers ───────────────────────────

class TestMatchers:
    def test_match_loc_assignment(self):
        expr = CppBinaryOp(
            left=CppVariableRef(name="x"), op=" = ",
            right=CppFunctionCall(name="f2c::loc",
                                  args=[CppVariableRef(name="p")]))
        assert match_loc_assignment(expr) == ("x", "p")

    def test_match_loc_assignment_no_match(self):
        expr = CppBinaryOp(
            left=CppVariableRef(name="y"), op=" = ",
            right=CppFunctionCall(name="foo", args=[]))
        assert match_loc_assignment(expr) is None

    def test_match_malloc_call(self):
        assert match_malloc_call(
            CppBinaryOp(left=CppVariableRef(name="ptr"), op=" = ",
                        right=CppFunctionCall(name="f2c::malloc",
                                              args=[CppLiteral(value="10")])),
            "ptr")
        assert not match_malloc_call(
            CppBinaryOp(left=CppVariableRef(name="p"), op=" = ",
                        right=CppFunctionCall(name="f2c::loc",
                                              args=[CppVariableRef(name="q")])),
            "p")

    def test_match_any_assignment(self):
        assert match_any_assignment(
            CppBinaryOp(left=CppVariableRef(name="foo"), op=" = ",
                        right=CppLiteral(value="42")),
            {"foo"}) == ("foo", CppLiteral(value="42"))
        assert match_any_assignment(
            CppBinaryOp(left=CppVariableRef(name="bar"), op=" = ",
                        right=CppLiteral(value="1")),
            {"foo"}) is None

    def test_match_reinterpret_to_data(self):
        expr = CppReinterpretCast(
            target_type="char*",
            inner=CppDataRef(inner=CppVariableRef(name="arr")))
        assert match_reinterpret_to_data(expr) == "arr"
        assert match_reinterpret_to_data(CppLiteral(value="1")) is None

    def test_match_reinterpret_to_data_nested(self):
        # *reinterpret_cast<T*>(reinterpret_cast<char*>(arr.data()) + 0)
        inner_cast = CppReinterpretCast(
            target_type="char*",
            inner=CppDataRef(inner=CppVariableRef(name="arr")))
        outer_cast = CppReinterpretCast(
            target_type="f2c_i8*",
            inner=CppPtrAdd(base=inner_cast, offset="0"))
        expr = CppDeref(inner=outer_cast)
        assert match_reinterpret_to_data(expr) == "arr"

    def test_match_equiv_assignment(self):
        assert match_equiv_assignment(
            CppBinaryOp(left=CppArrayRef(name="equiv", indices=[CppLiteral(value="1")]),
                        op=" = ", right=CppLiteral(value="5")),
            "equiv")
        assert not match_equiv_assignment(
            CppBinaryOp(left=CppArrayRef(name="other", indices=[CppLiteral(value="1")]),
                        op=" = ", right=CppLiteral(value="5")),
            "equiv")


# ── dedup_cpp_var_decls ─────────────────────────────────────────

class TestDedupCppVarDecls:
    def test_duplicate_top_level(self):
        body = [CppVarDecl(name="x"), CppVarDecl(name="x"), CppContinue()]
        result = dedup_cpp_var_decls(body)
        assert len(result) == 2  # second x removed

    def test_nested_for_body_deduped(self):
        loop = CppFor(body=[CppVarDecl(name="i"), CppVarDecl(name="i")])
        result = dedup_cpp_var_decls([CppVarDecl(name="i"), loop])
        # outer i kept; nested i declarations all removed (already seen)
        assert len(result) == 2
        assert len(result[1].body) == 0

    def test_if_branches(self):
        stmt = CppIf(then_body=[CppVarDecl(name="a"), CppVarDecl(name="a")],
                     else_body=[CppVarDecl(name="b")])
        result = dedup_cpp_var_decls([stmt])
        assert len(result[0].then_body) == 1
        assert len(result[0].else_body) == 1


# ── apply_data_inits ────────────────────────────────────────────

class TestApplyDataInits:
    def test_scalar_gets_static_init(self):
        body = [CppVarDecl(name="x", type=_int32())]
        result = apply_data_inits(body, {"x": "42"})
        assert result[0].is_static
        assert isinstance(result[0].init_expr, CppLiteral)
        assert result[0].init_expr.value == "42"

    def test_array_gets_assignment_after(self):
        arr = CppArrayType(element_type=_int32(), extents=["10"])
        body = [CppVarDecl(name="a", type=arr)]
        result = apply_data_inits(body, {"a": "5"})
        assert len(result) == 2
        assert isinstance(result[1], CppExprStmt)

    def test_empty_inits_returns_body(self):
        body = [CppVarDecl(name="x")]
        assert apply_data_inits(body, {}) is body

    def test_no_match_unchanged(self):
        body = [CppVarDecl(name="x", type=_int32())]
        result = apply_data_inits(body, {"y": "1"})
        assert len(result) == 1


# ── insert_assign_tracking_var ──────────────────────────────────

class TestAssignTracking:
    def test_inserts_at_front(self):
        body = [CppContinue()]
        result = insert_assign_tracking_var(body, "x")
        assert isinstance(result[0], CppVarDecl)
        assert result[0].name == "_f2c_assign_x"

    def test_idempotent(self):
        body = [CppVarDecl(name="_f2c_assign_x")]
        result = insert_assign_tracking_var(body, "x")
        assert len(result) == 1
