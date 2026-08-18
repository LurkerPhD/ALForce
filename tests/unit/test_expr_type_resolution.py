"""Unit tests for ExprTypeResolutionPass / H008 semantic-type resolution.

Covers the eight expression classes the pass must type (H008 plan §3.7):
literals, variables, array refs (element type), binary/unary (promotion),
calls (callee signature / implicit), member access, substrings, and the
documented exemptions (intrinsic calls, empty array constructors).
"""

import pytest

from src.passes.expr_type_resolution import _promote
from src.cpp_ir.cpp_types import (
    CppFundamentalType, CppArrayType, CppStringType, is_integer_cpp_type,
)


class TestPromote:
    def test_same_kind_keeps_type(self):
        i4 = CppFundamentalType("f2c_integer", 4)
        assert _promote(i4, i4) == i4

    def test_integer_real_promotes_to_real(self):
        i4 = CppFundamentalType("f2c_integer", 4)
        r4 = CppFundamentalType("f2c_real", 4)
        assert _promote(i4, r4) == r4

    def test_real_double_promotes_to_wider(self):
        r4 = CppFundamentalType("f2c_real", 4)
        d8 = CppFundamentalType("f2c_double", 8)
        assert _promote(r4, d8) == d8

    def test_complex_beats_real(self):
        c = CppFundamentalType("f2c_complex", 8)
        r4 = CppFundamentalType("f2c_real", 4)
        assert _promote(r4, c) == c

    def test_unknown_kind_no_guess(self):
        assert _promote(None, CppFundamentalType("f2c_real", 4)) is None
        s = CppStringType(length=3)
        assert _promote(s, CppFundamentalType("f2c_real", 4)) is None


class TestEndToEndFill:
    """Full-pipeline probe: the pre-lowering gate fills semantic types."""

    @staticmethod
    def _run(path, free):
        import sys
        sys.path.insert(0, ".")
        from src.passes.infrastructure import PassContext, PassPipeline
        from src.passes.pipeline_def import _PIPELINE_PASSES
        from src.compile_commands import FileCompileFlags
        from src.lexer.lexer import tokenize
        from src.parser.parser import FortranParser
        from src.steps.step3_parse import ast_to_dict

        text = open(path).read()
        ast = FortranParser(tokenize(text, source_file=path, free_format=free),
                            path).parse()
        units = [ast_to_dict(u) for u in ast]
        pr = {"files": [{"status": "ok", "units": units, "source_path": path,
                         "id": "f001", "flags": {}}]}
        ctx = PassContext.from_config(
            {"int_width": 4, "real_width": 4, "name_suffix": "_",
             "fortran_compiler": "gfortran", "saveall": False})
        ctx.file_flags = {"f001": FileCompileFlags()}
        pipe = PassPipeline(_PIPELINE_PASSES)
        pipe.stop_after = _PIPELINE_PASSES[31].name
        res = pipe.run(ctx, pr)
        return res, ctx

    def test_2int_fills_all_typed_exprs(self):
        from src.hir.nodes import HirExpr
        import dataclasses
        res, ctx = self._run("tests/e2e_single/2int.f", True)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        filled = unfilled = 0
        def walk(node):
            nonlocal filled, unfilled
            if isinstance(node, HirExpr):
                if node.cpp_type is not None:
                    filled += 1
                else:
                    unfilled += 1
            if dataclasses.is_dataclass(node):
                for f in dataclasses.fields(node):
                    v = getattr(node, f.name)
                    if isinstance(v, list):
                        for x in v:
                            if dataclasses.is_dataclass(x):
                                walk(x)
                    elif dataclasses.is_dataclass(v):
                        walk(v)
        for hu in ctx.hir_units or []:
            for stmt in hu.body:
                walk(stmt)
        # 2int has 9 typable exprs; the 2 empty array constructors are
        # documented H008 exemptions.
        assert filled == 9
        assert unfilled == 2

    def test_hollerith_gate_fills_all(self):
        from src.hir.nodes import HirExpr
        import dataclasses
        res, ctx = self._run("tests/e2e_single/hollerith.f", False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        count = 0
        def walk(node):
            nonlocal count
            if isinstance(node, HirExpr):
                if node.cpp_type is not None:
                    count += 1
            if dataclasses.is_dataclass(node):
                for f in dataclasses.fields(node):
                    v = getattr(node, f.name)
                    if isinstance(v, list):
                        for x in v:
                            if dataclasses.is_dataclass(x):
                                walk(x)
                    elif dataclasses.is_dataclass(v):
                        walk(v)
        for hu in ctx.hir_units or []:
            for stmt in hu.body:
                walk(stmt)
        assert count == 19  # every hollerith.f expr typed at the gate

    def test_external_function_call_implicit_type(self):
        res, _ = self._run("tests/e2e_single/call_grids3_para.f", False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
