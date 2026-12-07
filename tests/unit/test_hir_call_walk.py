"""Path A expression walkers must discover calls in every expression position.

Replaces legacy ``collect_func_calls`` unit tests with Path A verification
that ``BoundProgram`` constructs ``CallPlan``s and types ``FunctionCall``
nodes across:
1. ``SELECT CASE (selefun(n))`` selector expression,
2. ``CASE`` branch body,
3. ``IF (selefun(i) > 0)`` condition expression,
4. ``DO WHILE (selefun(i) > 0)`` loop condition,
5. Assignment RHS and nested unary/binary expressions.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.hir.semantic_plans import CallPlan  # noqa: E402
from alforce.hir.source_model import SourceSyntaxClass  # noqa: E402
from alforce.passes.infrastructure import PassContext  # noqa: E402
from alforce.passes.pipeline_def import create_full_pipeline  # noqa: E402
from alforce.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from alforce.steps.step3_parse import _parse_file_worker  # noqa: E402


def _run_call_probe(body_fortran: str, tmp_path: Path, fname: str):
    src = (
        "subroutine probe(n, i, r, x)\n"
        "  implicit none\n"
        "  external :: selefun\n"
        "  integer :: selefun, n, i, r, x\n"
        f"{body_fortran}\n"
        "end subroutine probe\n"
    )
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
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bp = ctx.bound_program
    assert bp is not None
    call_plans = [
        p for _, p in bp.operations
        if isinstance(p, CallPlan)
        and any(
            getattr(c.value.target, "fixed_abi_name", "") == "selefun_"
            for c in p.variant.cases
        )
    ]
    fn_nodes = [
        bn for bn in bp.nodes
        if bn.syntax.source.syntax_class is SourceSyntaxClass.FUNCTIONCALL
        and bp.expr_guarded_type(bn.node_id) is not None
    ]
    cpp = ctx._emitted[str(p)]["cpp"]
    return call_plans, fn_nodes, cpp


def test_select_case_selector_is_walked(tmp_path: Path) -> None:
    plans, fn_nodes, cpp = _run_call_probe(
        "  select case (selefun(n))\n  case (1)\n    r = 1\n  end select",
        tmp_path,
        "sel_expr.f90",
    )
    assert len(plans) == 1
    assert len(fn_nodes) == 1
    assert "F2C_ABI_PROC(selefun)(" in cpp


def test_select_case_case_body_is_walked(tmp_path: Path) -> None:
    plans, fn_nodes, cpp = _run_call_probe(
        "  select case (n)\n  case (1)\n    r = selefun(n)\n  end select",
        tmp_path,
        "sel_body.f90",
    )
    assert len(plans) == 1
    assert len(fn_nodes) == 1
    assert "F2C_ABI_PROC(selefun)(" in cpp


def test_if_condition_is_walked(tmp_path: Path) -> None:
    plans, fn_nodes, cpp = _run_call_probe(
        "  if (selefun(i) > 0) r = 1",
        tmp_path,
        "if_cond.f90",
    )
    assert len(plans) == 1
    assert len(fn_nodes) == 1
    assert "F2C_ABI_PROC(selefun)(" in cpp


def test_do_while_condition_is_walked(tmp_path: Path) -> None:
    plans, fn_nodes, cpp = _run_call_probe(
        "  do while (selefun(i) > 0)\n    i = i - 1\n  end do",
        tmp_path,
        "do_while.f90",
    )
    assert len(plans) == 1
    assert len(fn_nodes) == 1
    assert "F2C_ABI_PROC(selefun)(" in cpp


def test_assignment_value_and_target_are_walked(tmp_path: Path) -> None:
    plans, fn_nodes, cpp = _run_call_probe(
        "  x = selefun(i)",
        tmp_path,
        "assign_val.f90",
    )
    assert len(plans) == 1
    assert len(fn_nodes) == 1
    assert "F2C_ABI_PROC(selefun)(" in cpp


def test_nested_in_binary_and_unary(tmp_path: Path) -> None:
    plans, fn_nodes, cpp = _run_call_probe(
        "  x = -(1 + selefun(i))",
        tmp_path,
        "nested_expr.f90",
    )
    assert len(plans) == 1
    assert len(fn_nodes) == 1
    assert "F2C_ABI_PROC(selefun)(" in cpp
