"""
Unit tests for ``src/cpp_ir/analysis.py`` — CppIR tree analysis helpers.
"""

import pytest

from src.cpp_ir.analysis import body_has_goto_to
from src.cpp_ir.nodes import (
    CppCompound, CppFor, CppWhile, CppIf, CppGoto, CppLabel,
    CppSwitch, CppCase,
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
