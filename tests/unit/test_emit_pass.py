"""Unit tests for EmitPass — CppIR → C++ source text emission.

Verifies that the final pipeline stage correctly renders
CppTranslationUnit nodes into valid C++ source text.
"""

import pytest
from src.cpp_ir.nodes import (
    CppTranslationUnit, CppExternBlock, CppFunction, CppParam,
    CppVarDecl, CppExprStmt, CppReturn, CppCompound,
)
from src.cpp_ir.expressions import CppBinaryOp, CppVariableRef, CppLiteral
from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.emitter import emit_translation_unit, emit_header


# ── Helpers ────────────────────────────────────────────────────────

def _void_ptr_param(name: str) -> CppParam:
    return CppParam(name=name, type=CppFundamentalType("void", 0), is_void_ptr=True)


def _int32_type() -> CppFundamentalType:
    return CppFundamentalType("f2c_integer", 4)


# ── Tests ──────────────────────────────────────────────────────────

class TestEmitEmpty:
    """Minimal translation unit with no functions."""

    def test_empty_unit_emits_header_and_source(self):
        tu = CppTranslationUnit(
            source_path="test.f", header_name="test.h",
            compiler="gfortran",
        )
        cpp = emit_translation_unit(tu)
        hdr = emit_header(tu)

        assert '#include' in cpp
        assert '#pragma once' in hdr or 'TEST_H' in hdr.upper()


class TestEmitSingleFunction:
    """Single extern "C" function with simple body."""

    def test_void_subroutine(self):
        func = CppFunction(
            name="mysub_",
            return_type=CppFundamentalType("void", 0),
            params=[_void_ptr_param("a"), _void_ptr_param("b")],
            body=[
                CppExprStmt(expr_obj=CppBinaryOp(
                    left=CppVariableRef(name="a_"),
                    op=" = ",
                    right=CppVariableRef(name="b_"),
                )),
            ],
        )
        tu = CppTranslationUnit(
            source_path="test.f", header_name="test.h",
            compiler="gfortran",
            extern_c_blocks=[CppExternBlock(functions=[func])],
        )
        cpp = emit_translation_unit(tu)

        assert 'extern "C"' in cpp
        assert "mysub_" in cpp
        assert "void*" in cpp
        assert "a_ = b_" in cpp

    def test_var_decl_with_init(self):
        func = CppFunction(
            name="init_",
            return_type=CppFundamentalType("void", 0),
            params=[],
            body=[
                CppVarDecl(name="x", type=_int32_type(), init="{42}",
                           is_static=True),
            ],
        )
        tu = CppTranslationUnit(
            source_path="test.f", header_name="test.h",
            compiler="gfortran",
            extern_c_blocks=[CppExternBlock(functions=[func])],
        )
        cpp = emit_translation_unit(tu)

        assert "static f2c_integer x = {42}" in cpp

    def test_return_statement(self):
        func = CppFunction(
            name="getval_",
            return_type=_int32_type(),
            params=[],
            body=[
                CppReturn(value="42"),
            ],
        )
        tu = CppTranslationUnit(
            source_path="test.f", header_name="test.h",
            compiler="gfortran",
            extern_c_blocks=[CppExternBlock(functions=[func])],
        )
        cpp = emit_translation_unit(tu)

        assert "return 42" in cpp

    def test_compound_nesting(self):
        inner = CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name="i"),
            op=" = ",
            right=CppLiteral(value="0"),
        ))
        func = CppFunction(
            name="block_",
            return_type=CppFundamentalType("void", 0),
            params=[],
            body=[CppCompound(stmts=[inner])],
        )
        tu = CppTranslationUnit(
            source_path="test.f", header_name="test.h",
            compiler="gfortran",
            extern_c_blocks=[CppExternBlock(functions=[func])],
        )
        cpp = emit_translation_unit(tu)

        assert "{" in cpp
        assert "i = 0" in cpp


class TestEmitHeader:
    """Header generation."""

    def test_header_guard(self):
        tu = CppTranslationUnit(
            source_path="foo/bar.f", header_name="bar.h",
            compiler="gfortran",
        )
        hdr = emit_header(tu)

        assert "#pragma once" in hdr or "BAR_H" in hdr.upper()

    def test_header_has_include_common(self):
        tu = CppTranslationUnit(
            source_path="test.f", header_name="test.h",
            compiler="gfortran",
            includes=['"common.h"'],
        )
        hdr = emit_header(tu)

        assert "common.h" in hdr
