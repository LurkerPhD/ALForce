"""
Source-mapping tests (audit A1): Fortran source position propagation from
HIR through lowering to CppIR, ``#line`` emission, and mapping-table
extraction.
"""

from src.diagnostics import SourceLocation
from src.cpp_ir.emitter import (
    emit_translation_unit, extract_line_map,
)
from src.cpp_ir.nodes import (
    CppTranslationUnit, CppExternBlock, CppFunction, CppExprStmt, CppReturn,
)
from src.cpp_ir.expressions import CppLiteral, CppVariableRef
from src.cpp_ir.cpp_types import CppFundamentalType
from src.hir.nodes import (
    HirAssignment, HirVariable, HirLiteral,
)
from src.lowering.expr_hir import LowerContext
from src.lowering.stmt_hir import lower_stmt
from src.symbol_table import ScopedSymbolTable
from src.passes.infrastructure import PassContext
from src.passes.emit_pass import EmitPass


def _void():
    return CppFundamentalType("void", 0)


def _loc(line=7, file="t.f"):
    return SourceLocation(file=file, line=line, col=1)


def _tu(**kw):
    defaults = dict(source_path="t.f", header_name="t.h")
    defaults.update(kw)
    return CppTranslationUnit(**defaults)


def _func(body):
    return CppFunction(name="sub_", return_type=_void(), params=[], body=body)


def _emit_funcs(body, source_map=True):
    """Emit a TU containing one extern-C function with the given body."""
    tu = _tu()
    tu.extern_c_blocks = [CppExternBlock(functions=[_func(body)])]
    return emit_translation_unit(tu, source_map=source_map)


class TestLineDirectiveEmission:
    def test_statement_with_source_loc_emits_line_directive(self):
        stmt = CppExprStmt(expr_obj=CppLiteral(value="1"))
        stmt.source_loc = _loc()
        cpp = _emit_funcs([stmt])
        assert '#line 7 "t.f"' in cpp

    def test_line_directive_omitted_by_default(self):
        stmt = CppExprStmt(expr_obj=CppLiteral(value="1"))
        stmt.source_loc = _loc()
        cpp = _emit_funcs([stmt], source_map=False)
        assert '#line' not in cpp

    def test_consecutive_same_loc_deduped(self):
        s1 = CppExprStmt(expr_obj=CppLiteral(value="1"))
        s2 = CppExprStmt(expr_obj=CppLiteral(value="2"))
        s1.source_loc = s2.source_loc = _loc()
        cpp = _emit_funcs([s1, s2])
        assert cpp.count('#line 7 "t.f"') == 1

    def test_loc_change_emits_new_directive(self):
        s1 = CppExprStmt(expr_obj=CppLiteral(value="1"))
        s2 = CppExprStmt(expr_obj=CppLiteral(value="2"))
        s1.source_loc = _loc(line=7)
        s2.source_loc = _loc(line=9)
        cpp = _emit_funcs([s1, s2])
        assert '#line 7 "t.f"' in cpp
        assert '#line 9 "t.f"' in cpp


class TestExtractLineMap:
    def test_parses_directives(self):
        text = (
            "int x;\n"
            '#line 12 "a.f"\n'
            "x = 1;\n"
            '#line 14 "a.f"\n'
            "x = 2;\n"
        )
        m = extract_line_map(text)
        assert m == [
            {"out_line": 2, "in_file": "a.f", "in_line": 12},
            {"out_line": 4, "in_file": "a.f", "in_line": 14},
        ]

    def test_empty_when_no_directives(self):
        assert extract_line_map("int x;\nx = 1;\n") == []

    def test_escaped_quotes_unescaped(self):
        text = '#line 3 "a\\"b.f"\n'
        m = extract_line_map(text)
        assert m[0]["in_file"] == 'a"b.f'


class TestLoweringPropagation:
    def test_lower_stmt_propagates_source_loc(self):
        ctx = LowerContext(global_symbols=ScopedSymbolTable())
        stmt = HirAssignment(
            target=HirVariable(name="x"),
            value=HirLiteral(value="1"),
        )
        stmt.source_loc = _loc(line=3)
        lowered = lower_stmt(stmt, hu=None, ctx=ctx, declared={})
        assert lowered, "expected lowered statements"
        for s in lowered:
            assert s is not None
            assert getattr(s, "source_loc", None) is not None
            assert s.source_loc.line == 3

    def test_lower_stmt_without_source_loc_stays_none(self):
        ctx = LowerContext(global_symbols=ScopedSymbolTable())
        stmt = HirAssignment(
            target=HirVariable(name="x"),
            value=HirLiteral(value="1"),
        )
        lowered = lower_stmt(stmt, hu=None, ctx=ctx, declared={})
        assert lowered
        for s in lowered:
            assert getattr(s, "source_loc", None) is None

    def test_lower_expr_propagates_source_loc(self):
        from src.lowering.expr_hir import lower_expr
        expr = HirVariable(name="x")
        expr.source_loc = _loc(line=5)
        cpp = lower_expr(expr, LowerContext(global_symbols=ScopedSymbolTable()))
        assert cpp is not None
        assert getattr(cpp, "source_loc", None) is not None
        assert cpp.source_loc.line == 5


class TestEmitPassMap:
    def test_emit_pass_produces_map(self):
        stmt = CppExprStmt(expr_obj=CppLiteral(value="1"))
        stmt.source_loc = _loc(line=4)
        tu = _tu()
        tu.extern_c_blocks = [CppExternBlock(functions=[_func([stmt])])]
        ctx = PassContext()
        ctx.source_map = True
        ctx._cpp_units = [tu]
        result = EmitPass().run(ctx, {})
        assert result.ok
        emitted = ctx._emitted["t.f"]
        assert "#line 4 \"t.f\"" in emitted["cpp"]
        assert emitted["map"] == [{
            "out_line": emitted["cpp"].count("\n", 0,
                                             emitted["cpp"].index('#line 4 "t.f"')) + 1,
            "in_file": "t.f",
            "in_line": 4,
        }]
