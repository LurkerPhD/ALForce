"""Unit tests for ExprTypeResolutionPass / H008 semantic-type resolution.

Covers the eight expression classes the pass must type (H008 plan §3.7):
literals, variables, array refs (element type), binary/unary (promotion),
calls (callee signature / implicit), member access, substrings, and the
documented exemptions (intrinsic calls, empty array constructors).
"""

import pytest

from src.hir.semantic_values import DefaultKind, ExplicitKind, IntegerLiteral, IntrinsicCategory
from src.passes.solve_const import make_intrinsic_type, promote_numeric
from tests.unit.deck_path import deck_path


def _promote_default(left, right, int_w: int = 4, real_w: int = 4):
    if left is None or right is None:
        return None
    return promote_numeric(left, right, int_w, real_w)


class TestPromote:
    def test_same_kind_keeps_type(self):
        i4 = make_intrinsic_type(IntrinsicCategory.INTEGER, 4)
        assert _promote_default(i4, i4) == i4

    def test_integer_real_promotes_to_real(self):
        i4 = make_intrinsic_type(IntrinsicCategory.INTEGER, 4)
        r4 = make_intrinsic_type(IntrinsicCategory.REAL, 4)
        assert _promote_default(i4, r4) == r4

    def test_real_double_promotes_to_wider(self):
        r4 = make_intrinsic_type(IntrinsicCategory.REAL, 4)
        d8 = make_intrinsic_type(IntrinsicCategory.REAL, 8)
        assert _promote_default(r4, d8) == d8

    def test_complex_real_keeps_real_kind(self):
        # gfortran empirical: KIND(C4+R8)=8, KIND(C8+R4)=8 — the complex
        # result takes the REAL operand's component KIND, and remains COMPLEX.
        c = make_intrinsic_type(IntrinsicCategory.COMPLEX, 4)
        r4 = make_intrinsic_type(IntrinsicCategory.REAL, 4)
        r8 = make_intrinsic_type(IntrinsicCategory.REAL, 8)
        c8 = make_intrinsic_type(IntrinsicCategory.COMPLEX, 8)
        # complex4 + real4 → complex4  (component stays 4)
        assert _promote_default(r4, c) == c
        # complex4 + real8 → complex8  (component widens to 8, still COMPLEX)
        assert _promote_default(c, r8) == c8
        # complex8 + real4 → complex8
        assert _promote_default(r4, c8) == c8
        # complex8 + real8 → complex8
        assert _promote_default(c8, r8) == c8
        # The result must never be the bare real operand's type.
        assert _promote_default(c, r8) != r8

    def test_complex_complex_wider_kind(self):
        c4 = make_intrinsic_type(IntrinsicCategory.COMPLEX, 4)
        c8 = make_intrinsic_type(IntrinsicCategory.COMPLEX, 8)
        assert _promote_default(c4, c8) == c8

    def test_unknown_kind_no_guess(self):
        assert _promote_default(None, make_intrinsic_type(IntrinsicCategory.REAL, 4)) is None
        s = make_intrinsic_type(IntrinsicCategory.CHARACTER, None, 3)
        assert _promote_default(s, make_intrinsic_type(IntrinsicCategory.REAL, 4)) is None

    def test_default_kind_preservation(self):
        i_def = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
        r_def = make_intrinsic_type(IntrinsicCategory.REAL, None)
        res = _promote_default(i_def, r_def)
        assert res is not None
        assert res.category is IntrinsicCategory.REAL
        assert isinstance(res.kind, DefaultKind)
        assert isinstance(make_intrinsic_type(IntrinsicCategory.INTEGER, 4).kind, ExplicitKind)
        assert make_intrinsic_type(IntrinsicCategory.INTEGER, 4).kind.expression == IntegerLiteral(4, DefaultKind())


class TestEndToEndFill:
    """Full-pipeline probe: the pre-lowering gate fills semantic types."""

    @staticmethod
    def _run(path, free):
        from pathlib import Path
        import sys
        sys.path.insert(0, ".")
        from src.passes.infrastructure import PassContext
        from src.passes.pipeline_def import create_full_pipeline
        from src.steps.step2_preproc import _build_preproc_file_record
        from src.steps.step3_parse import _parse_file_worker

        p = Path(path)
        preproc = _build_preproc_file_record(
            {"id": "f001", "path": str(p), "flags": {}},
            [str(p.parent)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config(
            {"int_width": 4, "real_width": 4, "name_suffix": "_",
             "fortran_compiler": "gfortran", "saveall": False})
        pipe = create_full_pipeline()
        res = pipe.run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        return res, ctx

    def test_2int_fills_all_typed_exprs(self):
        # .f is fixed form; interpreting its column-6 continuation marker as
        # free-form text used to turn each constructor into an empty value.
        res, ctx = self._run(str(deck_path("2int.f")), False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        bp = ctx.bound_program
        assert bp is not None
        expr_facts = [n for n in bp.nodes if bp.expr_guarded_type(n.node_id) is not None]
        assert len(expr_facts) >= 10

    def test_hollerith_gate_fills_all(self, tmp_path):
        p = tmp_path / "holl.f"
        p.write_text(
            "      program p\n"
            "      character*3 hols(2)\n"
            "      data hols /1hX, 2hYz/\n"
            "      call show(1hx, 1)\n"
            "      call show(2hUs, 2)\n"
            "      end\n"
            "      subroutine show(hol, l)\n"
            "      character hol*(l)\n"
            "      write(6, '(a)') hol(1:l)\n"
            "      end\n",
            encoding="utf-8",
        )
        res, ctx = self._run(str(p), False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        bp = ctx.bound_program
        assert bp is not None
        expr_facts = [n for n in bp.nodes if bp.expr_guarded_type(n.node_id) is not None]
        assert len(expr_facts) >= 5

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

    def test_implicit_real8_kind_resolves_to_r8(self, tmp_path):
        """IMPLICIT REAL*8 (A-H,O-Z) must type X as f2c_r8, not f2c_r4."""
        p = tmp_path / "imp.f"
        p.write_text(
            "      SUBROUTINE S\n"
            "      IMPLICIT REAL*8 (A-H, O-Z)\n"
            "      X = 1.0D0\n"
            "      END\n",
            encoding="utf-8",
        )
        res, ctx = self._run(str(p), False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        bp = ctx.bound_program
        assert bp is not None
        cpp_text = "\n".join(v.get("cpp", "") for v in ctx._emitted.values())
        assert "f2c_r8 x;" in cpp_text or "f2c_r8 x =" in cpp_text, (
            f"IMPLICIT REAL*8 must emit x as f2c_r8:\n{cpp_text}"
        )

    def test_implicit_real8_kind_resolves_function_return_to_r8(self, tmp_path):
        """A FUNCTION under IMPLICIT REAL*8 must get an f2c_r8 return type."""
        p = tmp_path / "imp_fn.f"
        p.write_text(
            "      FUNCTION G()\n"
            "      IMPLICIT REAL*8 (A-H, O-Z)\n"
            "      G = 1.0D0/3.0D0\n"
            "      END\n",
            encoding="utf-8",
        )
        res, ctx = self._run(str(p), False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        cpp_text = "\n".join(v.get("cpp", "") for v in ctx._emitted.values())
        assert "f2c_r8 F2C_ABI_PROC(g)(" in cpp_text, (
            f"IMPLICIT REAL*8 must give FUNCTION g an f2c_r8 return:\n{cpp_text}"
        )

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
