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
from tests.unit.deck_path import deck_path


class TestPromote:
    def test_same_kind_keeps_type(self):
        i4 = CppFundamentalType("f2c_i4", 4)
        assert _promote(i4, i4) == i4

    def test_integer_real_promotes_to_real(self):
        i4 = CppFundamentalType("f2c_i4", 4)
        r4 = CppFundamentalType("f2c_r4", 4)
        assert _promote(i4, r4) == r4

    def test_real_double_promotes_to_wider(self):
        r4 = CppFundamentalType("f2c_r4", 4)
        d8 = CppFundamentalType("f2c_r8", 8)
        assert _promote(r4, d8) == d8

    def test_complex_real_keeps_real_kind(self):
        # gfortran empirical: KIND(C4+R8)=8, KIND(C8+R4)=8 — the complex
        # result takes the REAL operand's KIND.
        #
        # But KIND is the COMPONENT width, not the type: gfortran reports
        # `c4+r8` as KIND 8 and the result is still a COMPLEX (verified:
        # `print *, KIND(c4+r8)` prints 8, and assigning it to a complex
        # succeeds while `c4+r8` used where a real is required is a type
        # error).  Returning the real operand's TYPE here — which this test
        # used to assert — is what made `SQRT((X/S)**2 + (U/S)**2)` in
        # clahqr emit std::sqrt on a complex and produce NaN (R52 follow-up).
        c = CppFundamentalType("f2c_c8", 8)
        r4 = CppFundamentalType("f2c_r4", 4)
        r8 = CppFundamentalType("f2c_r8", 8)
        c8 = CppFundamentalType("f2c_c16", 16)
        # complex4 + real4 → complex4  (component stays 4)
        assert _promote(r4, c) == c
        # complex4 + real8 → complex8  (component widens to 8, still COMPLEX)
        assert _promote(c, r8) == c8
        # complex8 + real4 → complex8
        assert _promote(r4, c8) == c8
        # complex8 + real8 → complex8
        assert _promote(c8, r8) == c8
        # The result must never be the bare real operand's type.
        assert _promote(c, r8) != r8

    def test_complex_complex_wider_kind(self):
        c4 = CppFundamentalType("f2c_c8", 8)
        c8 = CppFundamentalType("f2c_c16", 16)
        assert _promote(c4, c8) == c8

    def test_unknown_kind_no_guess(self):
        assert _promote(None, CppFundamentalType("f2c_r4", 4)) is None
        s = CppStringType(length=3)
        assert _promote(s, CppFundamentalType("f2c_r4", 4)) is None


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
        # .f is fixed form; interpreting its column-6 continuation marker as
        # free-form text used to turn each constructor into an empty value.
        res, ctx = self._run(str(deck_path("2int.f")), False)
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
        # Fixed-form parsing retains both array-constructor value lists.
        assert filled == 54
        assert unfilled == 0

    def test_hollerith_gate_fills_all(self):
        from src.hir.nodes import HirExpr
        import dataclasses
        res, ctx = self._run(str(deck_path("hollerith.f")), False)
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
        from src.hir.semantic_plans import CallPlan, StatementFunctionPlan
        from src.passes.infrastructure import PassContext, PassPipeline
        from src.passes.pipeline_def import create_full_pipeline
        from src.steps.step2_preproc import _build_preproc_file_record
        from src.steps.step3_parse import _parse_file_worker

        src = deck_path("call_grids3_para.f")
        preproc = _build_preproc_file_record(
            {"id": src.stem, "path": str(src), "flags": {}},
            [str(src.parent)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config(
            {"int_width": 4, "real_width": 4, "name_suffix": "_",
             "fortran_compiler": "gfortran", "saveall": False}
        )
        pipe = create_full_pipeline()
        result = pipe.run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert result.ok, [d.message for d in result.diagnostics.errors()]
        bp = ctx.bound_program
        assert bp is not None
        assert any(isinstance(p, StatementFunctionPlan) for _, p in bp.operations)
        assert any(isinstance(p, CallPlan) for _, p in bp.operations)

    def test_implicit_real8_kind_resolves_to_r8(self):
        """IMPLICIT REAL*8 (A-H,O-Z) must type X as f2c_r8, not f2c_r4.

        Audit round 9 F2: the parser discarded IMPLICIT *KIND, silently
        demoting implicitly-typed variables to the default real width.  The
        e2e stdout diff cannot catch it (f2c_diff's 5% float tolerance masks
        the single-vs-double rounding), so assert the resolved C++ type
        directly.
        """
        import sys
        sys.path.insert(0, ".")
        from src.passes.infrastructure import PassContext, PassPipeline
        from src.passes.pipeline_def import _PIPELINE_PASSES
        from src.compile_commands import FileCompileFlags
        from src.lexer.lexer import tokenize
        from src.parser.parser import FortranParser
        from src.steps.step3_parse import ast_to_dict

        text = (
            "      SUBROUTINE S\n"
            "      IMPLICIT REAL*8 (A-H, O-Z)\n"
            "      X = 1.0D0\n"
            "      END\n"
        )
        ast = FortranParser(tokenize(text, source_file="imp.f",
                                     free_format=False), "imp.f").parse()
        units = [ast_to_dict(u) for u in ast]
        pr = {"files": [{"status": "ok", "units": units,
                         "source_path": "imp.f", "id": "f001",
                         "flags": {}}]}
        ctx = PassContext.from_config(
            {"int_width": 4, "real_width": 4, "name_suffix": "_",
             "fortran_compiler": "gfortran", "saveall": False})
        ctx.file_flags = {"f001": FileCompileFlags()}
        res = PassPipeline(_PIPELINE_PASSES).run(ctx, pr)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        # X is implicitly typed by the REAL*8 rule → resolved cpp_type r8.
        from src.symbol_table import ScopedSymbolTable
        sym = ctx.global_symbols.lookup("x")
        assert sym is not None, "x must be minted as an implicit variable"
        cpp = getattr(sym, "cpp_type", None)
        assert cpp is not None and getattr(cpp, "name", "") == "f2c_r8", (
            f"IMPLICIT REAL*8 must type x as f2c_r8, got {cpp!r} "
            "(silent double->float demotion, audit round 9 F2)")

    def test_implicit_real8_kind_resolves_function_return_to_r8(self):
        """A FUNCTION under IMPLICIT REAL*8 must get an f2c_r8 return type.

        Audit round 10 F2-A: round-9 F2 threaded *KIND into per-unit rules for
        IMPLICIT VARIABLES, but ``_resolve_function_return_types`` still read
        only the F77 default table — a callee FUNCTION whose body declares
        ``IMPLICIT REAL*8`` kept a demoted f2c_r4 return while the caller's
        variable became f2c_r8 (caller/callee inconsistency, real double
        result truncated to float).  The e2e stdout diff cannot catch it
        (f2c_diff's 5% float tolerance masks single-vs-double rounding), so
        assert the FUNCTION unit's resolved return type directly.
        """
        import sys
        sys.path.insert(0, ".")
        from src.passes.infrastructure import PassContext, PassPipeline
        from src.passes.pipeline_def import _PIPELINE_PASSES
        from src.compile_commands import FileCompileFlags
        from src.lexer.lexer import tokenize
        from src.parser.parser import FortranParser
        from src.steps.step3_parse import ast_to_dict

        text = (
            "      FUNCTION G()\n"
            "      IMPLICIT REAL*8 (A-H, O-Z)\n"
            "      G = 1.0D0/3.0D0\n"
            "      END\n"
        )
        ast = FortranParser(tokenize(text, source_file="imp.f",
                                     free_format=False), "imp.f").parse()
        units = [ast_to_dict(u) for u in ast]
        pr = {"files": [{"status": "ok", "units": units,
                         "source_path": "imp.f", "id": "f001",
                         "flags": {}}]}
        ctx = PassContext.from_config(
            {"int_width": 4, "real_width": 4, "name_suffix": "_",
             "fortran_compiler": "gfortran", "saveall": False})
        ctx.file_flags = {"f001": FileCompileFlags()}
        res = PassPipeline(_PIPELINE_PASSES).run(ctx, pr)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        # The FUNCTION's return type is set by its own IMPLICIT REAL*8 rule.
        fns = [hu for hu in ctx.hir_units
               if getattr(hu.kind, "name", "") == "FUNCTION"
               and hu.name and hu.name.lower() == "g"]
        assert len(fns) == 1, f"expected one FUNCTION g, found {len(fns)}"
        ret = getattr(fns[0], "return_type", None)
        assert ret is not None and getattr(ret, "name", "") == "f2c_r8", (
            f"IMPLICIT REAL*8 must give FUNCTION g an f2c_r8 return, got "
            f"{ret!r} (caller/callee kind mismatch, audit round 10 F2-A)")

    def test_function_result_clause_types_by_result_var_not_name(self, tmp_path):
        """A FUNCTION with RESULT(r) is typed by the RESULT variable's implicit
        type, not the function name's first letter (audit round 12 F2).

        ``FUNCTION IG() RESULT(RES); RES = 2.5`` — 'i' defaults INTEGER but the
        RESULT name RES is implicitly REAL, and per F2008 12.6.2.2 the function
        type follows the RESULT variable.  gfortran (with the RESULT visible via
        an explicit interface) calls IG() as REAL and prints 2.5; alforce typed
        the callee return by the name letter 'i' → f2c_i4, truncating to
        2.0.  Assert the FUNCTION unit's return type resolves to the RESULT
        variable's implicit type.
        """
        from src.hir.semantic_plans import ProcedurePlan, ResultKind, ResultProtocol
        from src.hir.semantic_values import ExplicitKind, IntegerLiteral, IntrinsicCategory
        from src.passes.infrastructure import PassContext
        from src.passes.pipeline_def import create_full_pipeline
        from src.steps.step2_preproc import _build_preproc_file_record
        from src.steps.step3_parse import _parse_file_worker

        path = tmp_path / "imp.f"
        path.write_text("      FUNCTION IG() RESULT(RES)\n      RES = 2.5\n      END\n")
        preproc = _build_preproc_file_record(
            {"id": "f001", "path": str(path), "flags": {}}, [str(tmp_path)], "gfortran")
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config({"int_width": 4, "real_width": 4,
                                       "name_suffix": "_", "fortran_compiler": "gfortran",
                                       "saveall": False})
        result = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]})
        assert result.ok, [d.message for d in result.diagnostics.errors()]
        assert ctx.bound_program is not None
        plans = [p for _, p in ctx.bound_program.operations
                 if isinstance(p, ProcedurePlan) and p.fixed_abi_name == "ig_"]
        assert len(plans) == 1
        for case in plans[0].result.cases:
            protocol = case.value
            assert isinstance(protocol, ResultProtocol) and protocol.kind is ResultKind.VALUE
            assert ctx.bound_program.names_for(protocol.entity)[0].emitted_name == "res"
            for type_case in protocol.type.cases:
                typ = type_case.value
                assert typ.category is IntrinsicCategory.REAL
                assert isinstance(typ.kind, ExplicitKind)
                assert isinstance(typ.kind.expression, IntegerLiteral)
                assert typ.kind.expression.value == 4
