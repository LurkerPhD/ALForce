"""A generic-interface call must resolve to its specific procedure in every expression position.

Tests Path A generic interface resolution (``SemanticSolvePass`` /
``OperationPlanPass`` / ``BoundLoweringPass``) across:
- binary RHS (``k = gen(j) + 1``)
- bare call RHS (``k = gen(j)``)
- IF condition (``if (gen(j) > 0)``)
- DO WHILE condition (``do while (gen(j) < 0)``)
- array subscript (``k = a(gen(j))``)
- nested IF body
- non-generic external call left alone (``other(j)``)
"""

from __future__ import annotations

from pathlib import Path

from src.hir.semantic_plans import BoundProcedureTarget, CallPlan, ExternalContract
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


_MODULE_CODE = (
    "module gm\n"
    "  implicit none\n"
    "  interface gen\n"
    "    module procedure gi\n"
    "  end interface\n"
    "contains\n"
    "  integer function gi(j)\n"
    "    integer, intent(in) :: j\n"
    "    gi = j + 1\n"
    "  end function gi\n"
    "end module gm\n"
)


def _run_caller(tmp_path: Path, caller_body: str) -> tuple[PassContext, str]:
    mod_path = tmp_path / "m.f90"
    mod_path.write_text(_MODULE_CODE, encoding="utf-8")
    caller_path = tmp_path / "t.f90"
    caller_path.write_text(
        "subroutine s(j)\n"
        "  use gm\n"
        "  implicit none\n"
        "  integer, intent(in) :: j\n"
        "  integer :: k, a(10)\n"
        "  integer, external :: other\n"
        "  a = 0\n"
        f"  {caller_body}\n"
        "end subroutine s\n",
        encoding="utf-8",
    )
    files = []
    for path in (mod_path, caller_path):
        preproc = _build_preproc_file_record(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": files}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return ctx, ctx._emitted[str(caller_path)]["cpp"]


def _resolved_callees(ctx: PassContext) -> list[str]:
    bp = ctx.bound_program
    assert bp is not None
    targets: list[str] = []
    for _, plan in bp.operations:
        if isinstance(plan, CallPlan):
            for case in plan.variant.cases:
                t = case.value.target
                if isinstance(t, BoundProcedureTarget):
                    targets.append(bp.names_for(t.entity)[0].emitted_name.lower())
                elif isinstance(t, ExternalContract):
                    targets.append(t.fixed_abi_name.rstrip("_").lower())
    return targets


def test_call_nested_in_binary_rhs_is_resolved(tmp_path: Path):
    """``k = gen(j) + 1`` — the call sits in an operand, not the whole RHS."""
    ctx, cpp = _run_caller(tmp_path, "k = gen(j) + 1")
    assert _resolved_callees(ctx) == ["gi"]
    assert "__gm_MOD_gi" in cpp or "F2C_ABI_MODULE(gm, gi)" in cpp
    assert "gen_(" not in cpp


def test_bare_call_rhs_is_resolved(tmp_path: Path):
    """``k = gen(j)`` — the bare RHS call resolves to ``gi``."""
    ctx, cpp = _run_caller(tmp_path, "k = gen(j)")
    assert _resolved_callees(ctx) == ["gi"]
    assert "__gm_MOD_gi" in cpp or "F2C_ABI_MODULE(gm, gi)" in cpp
    assert "gen_(" not in cpp


def test_call_in_if_condition_is_resolved(tmp_path: Path):
    """``if (gen(j) > 0)`` — call inside an IF condition."""
    ctx, cpp = _run_caller(tmp_path, "if (gen(j) > 0) k = 1")
    assert _resolved_callees(ctx) == ["gi"]
    assert "__gm_MOD_gi" in cpp or "F2C_ABI_MODULE(gm, gi)" in cpp
    assert "gen_(" not in cpp


def test_call_in_do_while_condition_is_resolved(tmp_path: Path):
    """``do while (gen(j) < 0)`` — call inside a DO WHILE condition."""
    ctx, cpp = _run_caller(tmp_path, "do while (gen(j) < 0)\n    k = 1\n  end do")
    assert _resolved_callees(ctx) == ["gi"]
    assert "__gm_MOD_gi" in cpp or "F2C_ABI_MODULE(gm, gi)" in cpp
    assert "gen_(" not in cpp


def test_call_in_array_subscript_is_resolved(tmp_path: Path):
    """``k = a(gen(j))`` — call inside an array subscript."""
    ctx, cpp = _run_caller(tmp_path, "k = a(gen(j))")
    assert _resolved_callees(ctx) == ["gi"]
    assert "__gm_MOD_gi" in cpp or "F2C_ABI_MODULE(gm, gi)" in cpp
    assert "gen_(" not in cpp


def test_call_inside_a_nested_body_is_resolved(tmp_path: Path):
    """``if (j > 0) then; k = gen(j); end if`` — call inside a nested IF body."""
    ctx, cpp = _run_caller(tmp_path, "if (j > 0) then\n    k = gen(j)\n  end if")
    assert _resolved_callees(ctx) == ["gi"]
    assert "__gm_MOD_gi" in cpp or "F2C_ABI_MODULE(gm, gi)" in cpp
    assert "gen_(" not in cpp


def test_non_generic_name_is_left_alone(tmp_path: Path):
    """A non-generic external call is not rewritten to ``gi``."""
    ctx, cpp = _run_caller(tmp_path, "k = other(j)")
    assert _resolved_callees(ctx) == ["other"]
    assert "F2C_ABI_PROC(other)(" in cpp
    assert "__gm_MOD_gi" not in cpp and "F2C_ABI_MODULE(gm, gi)" not in cpp
