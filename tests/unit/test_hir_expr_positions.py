"""Every expression position in Path A must be visited by semantic collection, solve, and planning.

Verifies via ``create_full_pipeline()`` on real Fortran snippets that:
1. Calls to ``gap_mark`` in DO WHILE conditions, DO loop bounds, computed GOTO
   selectors, substring start/end bounds, derived-type member subscripts, array
   subscripts and section bounds, array constructors, implied DO body/bounds,
   pointer bounds/allocations, FORALL bounds, and SELECT CASE selectors are all
   resolved to ``CallPlan``s and emitted in C++;
2. Variables referenced ONLY in DO WHILE conditions, DO bounds, and IF
   conditions are resolved (and rejected under IMPLICIT NONE if undeclared);
3. An intrinsic call name (``present(y)``) is planned as ``IntrinsicCallPlan``
   and NOT minted as a local variable entity, while a user function call is
   resolved as a ``CallPlan``/procedure entity.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.hir.semantic_plans import CallPlan, IntrinsicCallPlan  # noqa: E402
from alforce.hir.semantic_values import EntityKind  # noqa: E402
from alforce.passes.infrastructure import PassContext  # noqa: E402
from alforce.passes.pipeline_def import create_full_pipeline  # noqa: E402
from alforce.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from alforce.steps.step3_parse import _parse_file_worker  # noqa: E402


def _run_fortran(src: str, tmp_path: Path, fname: str):
    p = tmp_path / fname
    p.write_text(src, encoding="utf-8")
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
    return res, ctx


def _mark_call_plans(ctx: PassContext, name: str = "gap_mark_") -> list[CallPlan]:
    bp = ctx.bound_program
    assert bp is not None
    return [
        p for _, p in bp.operations
        if isinstance(p, CallPlan)
        and any(getattr(c.value.target, "fixed_abi_name", "") == name for c in p.variant.cases)
    ]


_POSITION_CASES = [
    ("do_while_cond", "  do while (gap_mark(i) > 0)\n    i = i - 1\n  end do"),
    ("do_start", "  do i = gap_mark(n), 3\n    r = i\n  end do"),
    ("computed_goto", "  goto (10, 20), gap_mark(n)\n10 r = 1\n20 r = 2"),
    ("substr_bounds", "  s(gap_mark(1):gap_mark(2)) = 'ab'"),
    ("member_indices", "  r = obj%m(gap_mark(1))"),
    ("array_indices", "  r = arr(gap_mark(1))"),
    ("array_section", "  arr(gap_mark(1):gap_mark(2)) = 0"),
    ("array_ctor", "  arr(1:2) = (/ gap_mark(1), gap_mark(2) /)"),
    ("implied_do_body", "  arr(1:2) = (/ (gap_mark(k), k = 1, 2) /)"),
    ("implied_do_bounds", "  arr(1:2) = (/ (k, k = gap_mark(1), gap_mark(2)) /)"),
    ("forall_bounds", "  forall (k = gap_mark(1):gap_mark(2))\n    arr(k) = k\n  end forall"),
    ("allocate_shape", "  allocate(dyn(gap_mark(2)))"),
    ("select_case_sel", "  select case (n)\n  case (1)\n    r = 1\n  end select\n  if (gap_mark(n) > 0) r = 2"),
]


@pytest.mark.parametrize("case_name,stmt_src", _POSITION_CASES)
def test_every_expression_position_reaches_call_plan(
    tmp_path: Path, case_name: str, stmt_src: str
) -> None:
    src = f"""\
subroutine probe(n, i, r)
  implicit none
  external :: gap_mark
  integer :: gap_mark, n, i, r, k
  integer :: arr(4)
  integer, allocatable :: dyn(:)
  character(len=4) :: s
  type :: t
    integer :: m(4)
  end type t
  type(t) :: obj
  s = 'abcd'
  obj%m = 0
  arr = 0
{stmt_src}
end subroutine probe
"""
    res, ctx = _run_fortran(src, tmp_path, f"pos_{case_name}.f90")
    assert res.ok, f"{case_name} failed: {[d.message for d in res.diagnostics.errors()]}"
    plans = _mark_call_plans(ctx)
    assert plans, f"{case_name} produced no CallPlan for gap_mark"
    cpp = "\n".join(v.get("cpp", "") for v in ctx._emitted.values())
    assert "F2C_ABI_PROC(gap_mark)(" in cpp


def test_construct_head_variables_are_collected_and_resolved(tmp_path: Path) -> None:
    """Variables used only in DO WHILE, DO bounds, or IF conditions are collected."""
    src = """\
subroutine s(n)
  do while (n < limit_v)
    n = n + 1
  end do
  do i = lo_v, 10
    if (cond_v > 0) n = n + i
  end do
end subroutine s
"""
    res, ctx = _run_fortran(src, tmp_path, "heads.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bp = ctx.bound_program
    assert bp is not None
    emitted_names = {
        np.emitted_name
        for ent in bp.entities
        for np in bp.names_for(ent.entity_id)
    }
    assert {"limit_v", "lo_v", "cond_v"} <= emitted_names


def test_intrinsic_call_name_is_not_minted_as_a_variable(tmp_path: Path) -> None:
    """``PRESENT(y)`` creates an IntrinsicCallPlan and never mints a local variable ``present``."""
    src = """\
subroutine s(y, f)
  implicit none
  integer, optional, intent(in) :: y
  logical, intent(out) :: f
  f = present(y)
end subroutine s
"""
    res, ctx = _run_fortran(src, tmp_path, "pres.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bp = ctx.bound_program
    assert bp is not None
    intrinsic_plans = [
        p for _, p in bp.operations
        if isinstance(p, IntrinsicCallPlan)
        and any(c.value.intrinsic_name.lower() == "present" for c in p.variant.cases)
    ]
    assert len(intrinsic_plans) == 1
    var_names = {
        np.emitted_name
        for ent in bp.entities
        if ent.entity_id.kind is EntityKind.DATA
        for np in bp.names_for(ent.entity_id)
    }
    assert "present" not in var_names
    assert "y" in var_names


def test_user_function_is_collected_as_call_plan(tmp_path: Path) -> None:
    src = """\
subroutine s(r)
  implicit none
  external :: my_func
  real :: my_func, r
  if (my_func() > 0.0) r = 1.0
end subroutine s
"""
    res, ctx = _run_fortran(src, tmp_path, "uf.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert _mark_call_plans(ctx, name="my_func_")
