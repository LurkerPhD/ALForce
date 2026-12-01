"""Unit tests for OpenMP directive reattachment across preprocessor choices."""

from __future__ import annotations

from pathlib import Path

from src.cpp_ir.emitter import emit_translation_unit
from src.cpp_ir.expressions import CppBinaryOp, CppLiteral, CppVariableRef
from src.cpp_ir.nodes import (
    CppExprStmt,
    CppFor,
    CppFunction,
    CppOmpDirective,
    CppPreprocessorArm,
    CppPreprocessorChoice,
    CppTranslationUnit,
    CppVarDecl,
    CppExternBlock,
)
from src.cpp_ir.cpp_types import CppFundamentalType
from src.lowering.bound_omp import reattach_pending_omp_directives
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def test_openmp_guard_choice_unwrapped_before_loop(tmp_path: Path) -> None:
    """#if defined(_OPENMP) around OpenMP directives unwraps onto the following loop."""
    src = tmp_path / "sb.F"
    src.write_text(
        """\
      SUBROUTINE SB(N)
      INTEGER N, I, S
      S = 0
#if defined(_OPENMP)
!$OMP PARALLEL
!$OMP MASTER
#endif
      DO 10 I = 1, N
      S = S + I
   10 CONTINUE
#if defined(_OPENMP)
!$OMP END MASTER
!$OMP END PARALLEL
#endif
      WRITE (6, *) S
      END
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    lines = ctx._emitted[str(src)]["cpp"].splitlines()
    pragmas = [i for i, ln in enumerate(lines) if ln.startswith("#pragma omp")]
    assert len(pragmas) == 2
    assert pragmas[1] == pragmas[0] + 1
    assert lines[pragmas[1] + 1].lstrip().startswith("for (")


def test_custom_macro_omp_choice_moves_past_loop_prelude() -> None:
    """Custom macro choice wrapping OMP pragmas moves past _do_* decl/init onto the loop."""
    choice = CppPreprocessorChoice(
        arms=[
            CppPreprocessorArm("#ifdef USE_MY_OMP", [CppOmpDirective(payload="parallel do", mapped=True)]),
            CppPreprocessorArm("#else", []),
        ],
        end_directive="#endif",
    )
    decl = CppVarDecl(name="_do_end_1", type=CppFundamentalType("f2c_i4", 4))
    assign = CppExprStmt(
        expr_obj=CppBinaryOp(
            left=CppVariableRef(name="_do_end_1"),
            op=" = ",
            right=CppVariableRef(name="n"),
        )
    )
    loop = CppFor(
        init="i = 1",
        cond_obj=CppBinaryOp(
            left=CppVariableRef(name="i"),
            op=" <= ",
            right=CppVariableRef(name="_do_end_1"),
        ),
        incr="++i",
        body=[CppExprStmt(expr_obj=CppLiteral(value="0"))],
    )
    reattached = reattach_pending_omp_directives([choice, decl, assign, loop])
    assert isinstance(reattached[0], CppVarDecl)
    assert isinstance(reattached[1], CppExprStmt)
    assert isinstance(reattached[2], CppPreprocessorChoice)
    assert isinstance(reattached[3], CppFor)
    tu = CppTranslationUnit(
        extern_c_blocks=[
            CppExternBlock(functions=[CppFunction(name="f", body=reattached)])
        ]
    )
    cpp = emit_translation_unit(tu)
    assert "#ifdef USE_MY_OMP" in cpp
    assert "#pragma omp parallel do" in cpp
