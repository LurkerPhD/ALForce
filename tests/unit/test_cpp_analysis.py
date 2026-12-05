"""
Unit tests for ``src/cpp_ir/analysis.py`` — CppIR tree analysis helpers.
"""

import pytest

from src.cpp_ir.analysis import body_defines_label, body_has_goto_to, collect_cpp_var_names
from src.cpp_ir.expressions import (
    CppArrayRef, CppFunctionCall, CppSubstringRef, CppVariableRef, CppVoidPtrRef,
)
from src.cpp_ir.nodes import (
    CppCompound, CppFor, CppWhile, CppIf, CppGoto, CppLabel,
    CppSwitch, CppCase, CppReadStmt, CppWriteStmt, CppVarDecl,
    CppPreprocessorArm, CppPreprocessorChoice,
)


class TestBodyHasGotoTo:
    def test_direct_goto(self):
        assert body_has_goto_to([CppGoto(label=10)], 10)
        assert not body_has_goto_to([CppGoto(label=10)], 20)

    def test_compound_nested(self):
        body = [CppCompound(stmts=[CppGoto(label=5)])]
        assert body_has_goto_to(body, 5)

    def test_for_body(self):
        body = [CppFor(body=[CppGoto(label=7)])]
        assert body_has_goto_to(body, 7)

    def test_while_body(self):
        body = [CppWhile(body=[CppGoto(label=9)])]
        assert body_has_goto_to(body, 9)

    def test_if_branches(self):
        body = [CppIf(then_body=[CppGoto(label=1)], else_body=[CppGoto(label=2)])]
        assert body_has_goto_to(body, 1)
        assert body_has_goto_to(body, 2)
        assert not body_has_goto_to(body, 3)

    def test_switch_cases(self):
        body = [CppSwitch(cases=[CppCase(body=[CppGoto(label=4)])])]
        assert body_has_goto_to(body, 4)

    def test_deeply_nested_miss(self):
        body = [CppCompound(stmts=[CppFor(body=[CppIf(then_body=[CppGoto(label=1)])])])]
        assert not body_has_goto_to(body, 99)

    def test_empty(self):
        assert not body_has_goto_to([], 1)


def test_preprocessor_arms_keep_goto_targets_and_definitions_visible():
    tree = [CppCompound(stmts=[CppPreprocessorChoice(arms=[
        CppPreprocessorArm(directive="#if A", body=[CppGoto(label=30)]),
        CppPreprocessorArm(directive="#else", body=[CppLabel(label=40)]),
    ])])]

    assert body_has_goto_to(tree, 30)
    assert not body_has_goto_to(tree, 40)
    assert body_defines_label(tree, 40)
    assert not body_defines_label(tree, 30)


def test_collect_variable_names_walks_expression_operands_and_io_destinations():
    body = [
        CppVarDecl(name="unused_declaration"),
        CppIf(
            cond_obj=CppVariableRef(name="enabled"),
            then_body=[CppReadStmt(
                unit="input_unit",
                items=[CppArrayRef(name="grid", indices=[CppVariableRef(name="row")])],
            )],
            else_body=[CppWriteStmt(
                unit="6", internal_file="record(1)", iostat_var="error_code",
                items=[CppFunctionCall(name="render_value", args=[
                    CppSubstringRef(name="label"),
                    CppVoidPtrRef(name="payload"),
                    CppVariableRef(name=""),
                ])],
            )],
        ),
    ]

    assert collect_cpp_var_names(body) == {
        "enabled", "input_unit", "grid", "row", "record", "error_code", "label", "payload",
    }
    assert collect_cpp_var_names([]) == set()
