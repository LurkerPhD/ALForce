"""Unit tests for OpenMP directive reattachment across preprocessor choices."""

from __future__ import annotations

from pathlib import Path
import pytest

from alforce.cpp_ir.emitter import emit_translation_unit
from alforce.cpp_ir.expressions import CppBinaryOp, CppLiteral, CppVariableRef
from alforce.cpp_ir.nodes import (
    CppCompound,
    CppPreprocDirective,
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
from alforce.cpp_ir.cpp_types import CppFundamentalType
from alforce.lowering.bound_omp import lower_omp_directive, omp_payload_to_c, reattach_pending_omp_directives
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


def test_critical_block_wraps_multiple_statements_in_compound(tmp_path: Path) -> None:
    """!$omp critical(name) ... !$omp end critical(name) wraps all enclosed statements in braces."""
    src = tmp_path / "crit.F90"
    src.write_text(
        """\
module crit_mod
  implicit none
contains
  subroutine push_item(a, b, flag)
    integer, intent(inout) :: a, b
    logical, intent(in) :: flag
    !$omp critical(my_crit)
    a = a + 1
    if (flag) then
      b = b + 2
    else
      b = b + 3
    end if
    !$omp end critical(my_crit)
  end subroutine push_item
end module crit_mod
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "#pragma omp critical(my_crit)\n    {" in cpp
    assert "a = a + 1;" in cpp
    assert "b = b + 2;" in cpp
    assert "b = b + 3;" in cpp


def test_nested_parallel_and_critical_blocks_wrap_cleanly(tmp_path: Path) -> None:
    """Nested !$omp parallel ... !$omp critical ... !$omp end critical ... !$omp end parallel wraps both."""
    src = tmp_path / "nest.F90"
    src.write_text(
        """\
module nest_mod
  implicit none
contains
  subroutine work(a, b)
    integer, intent(inout) :: a, b
    !$omp parallel default(none) shared(a, b)
    a = a + 1
    !$omp critical
    b = b + 1
    a = a + 2
    !$omp end critical
    !$omp end parallel
  end subroutine work
end module nest_mod
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "#pragma omp parallel" in cpp
    assert "#pragma omp critical" in cpp
    # Outer parallel wraps a = a + 1 and the inner critical compound
    lines = cpp.splitlines()
    par_idx = next(i for i, ln in enumerate(lines) if ln.startswith("#pragma omp parallel"))
    assert lines[par_idx + 1].strip() == "{"
    crit_idx = next(i for i, ln in enumerate(lines) if ln.startswith("#pragma omp critical"))
    assert lines[crit_idx + 1].strip() == "{"


def test_matching_openmp_choices_merge_each_arm_before_the_last_nested_loop():
    first = CppPreprocessorChoice(
        arms=[
            CppPreprocessorArm("#ifdef USE_ACCEL", [CppOmpDirective(payload="target")]),
            CppPreprocessorArm("#else", [CppOmpDirective(payload="parallel")]),
        ],
        end_directive="#endif",
    )
    second = CppPreprocessorChoice(
        arms=[
            CppPreprocessorArm("#ifdef USE_ACCEL", [CppOmpDirective(payload="teams distribute")]),
            CppPreprocessorArm("#else", [CppOmpDirective(payload="for")]),
        ],
        end_directive="#endif",
    )
    earlier = CppFor(init="j = 0", incr="++j")
    selected = CppFor(init="i = 0", incr="++i")
    trailing = CppExprStmt(expr_obj=CppVariableRef(name="after_loop"))
    inner = CppCompound(stmts=[selected, trailing])
    compound = CppCompound(stmts=[earlier, inner])
    marker = CppPreprocDirective(text="#define ENABLE_LOOP 1")

    reattached = reattach_pending_omp_directives([first, marker, second, compound])

    assert reattached == [marker, compound]
    assert compound.stmts == [earlier, inner]
    choice, loop, retained = inner.stmts
    assert loop is selected and retained is trailing
    assert [(arm.directive, [stmt.payload for stmt in arm.body]) for arm in choice.arms] == [
        ("#ifdef USE_ACCEL", ["target", "teams distribute"]),
        ("#else", ["parallel", "for"]),
    ]


def test_guarded_openmp_choices_unwrap_only_when_the_other_arm_is_empty():
    parallel = CppOmpDirective(payload="parallel")
    serial = CppOmpDirective(payload="single")
    openmp = CppPreprocessorChoice(arms=[
        CppPreprocessorArm("#if defined _OPENMP", [parallel]),
        CppPreprocessorArm("#else", []),
    ])
    both = CppPreprocessorChoice(arms=[
        CppPreprocessorArm("#ifdef _OPENMP", [parallel]),
        CppPreprocessorArm("#else", [serial]),
    ])
    empty = CppPreprocessorChoice(arms=[CppPreprocessorArm("#ifdef EMPTY", [])])
    loop = CppFor(init="i = 0", incr="++i")
    assert reattach_pending_omp_directives([empty, openmp, loop]) == [parallel, loop]
    assert reattach_pending_omp_directives([both, loop]) == [both, loop]


def test_openmp_stays_before_a_nonloop_statement_and_before_a_compound_without_loops():
    directive = CppOmpDirective(payload="flush")
    update = CppExprStmt(expr_obj=CppBinaryOp(
        left=CppVariableRef(name="user_variable"), op=" = ", right=CppLiteral(value="1"),
    ))
    loop = CppFor(init="i = 0", incr="++i")
    assert reattach_pending_omp_directives([directive, update, loop]) == [directive, update, loop]
    compound = CppCompound(stmts=[update])
    assert reattach_pending_omp_directives([directive, compound]) == [directive, compound]
    assert compound.stmts == [update]


@pytest.mark.parametrize(("source", "expected", "mapped"), [
    ("", None, True),
    ("  END PARALLEL DO  ", None, True),
    ("PARALLEL  DO PRIVATE(class) SCHEDULE(STATIC)", "parallel for private(class_) schedule(static)", True),
    ("WORKSHARE", "workshare", False),
    ("TEAMS DISTRIBUTE SIMD COLLAPSE(2)", "teams distribute simd collapse(2)", True),
    ("UNSUPPORTED", "unsupported", False),
])
def test_omp_payload_normalizes_directive_but_preserves_clause_roles(source, expected, mapped):
    assert omp_payload_to_c(source) == (expected, mapped)
    lowered = lower_omp_directive(source)
    if expected is None:
        assert lowered == []
    else:
        directive, = lowered
        assert (directive.payload, directive.mapped) == (expected, mapped)


def test_openmp_reattachment_recurses_into_choices_with_ordinary_statements():
    directive = CppOmpDirective(payload="for")
    hoisted = CppVarDecl(name="_do_end")
    loop = CppFor(init="i = 0", incr="++i")
    otherwise = CppExprStmt(expr_obj=CppLiteral(value="0"))
    choice = CppPreprocessorChoice(arms=[
        CppPreprocessorArm("#ifdef FAST", [directive, hoisted, loop]),
        CppPreprocessorArm("#else", [otherwise]),
    ])
    result, = reattach_pending_omp_directives([choice])

    assert result.end_directive == choice.end_directive
    assert [arm.directive for arm in result.arms] == ["#ifdef FAST", "#else"]
    assert result.arms[0].body == [hoisted, directive, loop]
    assert result.arms[1].body == [otherwise]
