"""
Source-mapping tests: Fortran source span propagation through Path A
(``SourceProgram`` -> ``BoundProgram``), ``CppStatement.source_loc`` ->
``#line`` emission in ``src/cpp_ir/emitter.py``, and mapping-table extraction
in ``EmitPass``.
"""

from pathlib import Path

from alforce.diagnostics import SourceLocation
from alforce.cpp_ir.emitter import (
    emit_translation_unit, extract_line_map,
)
from alforce.cpp_ir.nodes import (
    CppTranslationUnit, CppExternBlock, CppFunction, CppExprStmt,
)
from alforce.cpp_ir.expressions import CppLiteral
from alforce.cpp_ir.cpp_types import CppFundamentalType
from alforce.hir.source_model import SourceSyntaxClass
from alforce.passes.infrastructure import PassContext
from alforce.passes.emit_pass import EmitPass
from alforce.passes.pipeline_def import create_full_pipeline
from alforce.steps.step2_preproc import _build_preproc_file_record
from alforce.steps.step3_parse import _parse_file_worker, parse_file_to_source_program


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


class TestPathASourceSpanPropagation:
    def test_source_and_bound_program_preserve_line_numbers(self, tmp_path: Path):
        p = tmp_path / "span_map.f90"
        p.write_text(
            "program p\n"         # line 1
            "  implicit none\n"   # line 2
            "  integer :: x\n"    # line 3
            "  x = 1\n"           # line 4
            "  x = x + 2\n"       # line 5
            "end program p\n",    # line 6
            encoding="utf-8",
        )
        prog = parse_file_to_source_program(str(p), [str(tmp_path)], "gfortran")
        assigns = [n for n in prog.nodes if n.syntax_class is SourceSyntaxClass.ASSIGNMENT]
        assert sorted(a.origin.source_span.start_line for a in assigns) == [4, 5]

        pre = _build_preproc_file_record(
            {"id": p.stem, "path": str(p), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config(
            {
                "int_width": 4,
                "real_width": 4,
                "name_suffix": "_",
                "fortran_compiler": "gfortran",
                "saveall": False,
            }
        )
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        bp = ctx.bound_program
        assert bp is not None
        assert bp.source_path(bp.file_paths[0][0]) == str(p)
        bound_assigns = [
            bn for bn in bp.nodes
            if bn.syntax.source.syntax_class is SourceSyntaxClass.ASSIGNMENT
        ]
        assert sorted(bn.syntax.source.origin.source_span.start_line for bn in bound_assigns) == [4, 5]
        bound_binops = [
            bn for bn in bp.nodes
            if bn.syntax.source.syntax_class is SourceSyntaxClass.BINARYOP
        ]
        assert len(bound_binops) == 1
        assert bound_binops[0].syntax.source.origin.source_span.start_line == 5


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
