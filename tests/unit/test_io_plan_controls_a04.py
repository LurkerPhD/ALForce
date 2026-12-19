"""Tests for A04: typed IOControlValue variants and IOPlan-driven I/O lowering."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from alforce.hir.semantic_builder import BoundValidationError
from alforce.hir.semantic_plans import (
    IOControl,
    IOControlKind,
    IODefaultControl,
    IOExpressionControl,
    IOFormatStringControl,
    IOIntegerControl,
    IOLabelControl,
    IOLiteralControl,
    IOPlan,
    IOReferenceControl,
    IOStarControl,
)
from alforce.hir.semantic_values import EntityKind, GuardedCase, GuardedValue, OperationID
from alforce.passes.bound_validation import validate_bound_program
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


def _compile_io(tmp_path: Path, code: str) -> tuple[PassContext, str]:
    p = tmp_path / "io_prog.f90"
    p.write_text(code, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": "io_prog", "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return ctx, ctx._emitted[str(p)]["cpp"]


def _io_controls_list(ctx: PassContext) -> list[tuple[IOPlan, dict[IOControlKind, object]]]:
    bp = ctx.bound_program
    assert bp is not None
    out: list[tuple[IOPlan, dict[IOControlKind, object]]] = []
    for _, plan in bp.operations:
        if not isinstance(plan, IOPlan):
            continue
        ctrls: dict[IOControlKind, object] = {}
        for ctrl_gv in plan.controls:
            val = ctrl_gv.cases[0].value
            ctrls[val.kind] = val.value
        out.append((plan, ctrls))
    return out


def test_io_plan_typed_controls_and_lowering(tmp_path: Path) -> None:
    code = """\
program p
  implicit none
  integer :: u, x
  logical :: ex
  character(len=16) :: buf
  u = 6
  x = 42
  write(u, 100) x
  write(*, *) x
  write(buf, '(I4)') x
  write(6, *) x
  inquire(file='a.txt', exist=ex)
100 format(i4)
end program p
"""
    ctx, cpp = _compile_io(tmp_path, code)
    plans = _io_controls_list(ctx)
    assert len(plans) == 5

    # 1. write(u, 100) x
    p0, c0 = plans[0]
    assert isinstance(p0.plan_id.owner, OperationID)
    assert isinstance(c0[IOControlKind.UNIT], (IOExpressionControl, IOReferenceControl))
    if isinstance(c0[IOControlKind.UNIT], IOExpressionControl):
        assert c0[IOControlKind.UNIT].expression != p0.plan_id.owner.node_id
    assert isinstance(c0[IOControlKind.FORMAT], IOLabelControl)
    assert c0[IOControlKind.FORMAT].label.kind is EntityKind.SYNTHETIC

    # 2. write(*, *) x
    _, c1 = plans[1]
    assert isinstance(c1[IOControlKind.UNIT], IOStarControl)
    assert isinstance(c1[IOControlKind.FORMAT], IOStarControl)

    # 3. write(buf, '(I4)') x
    p2, c2 = plans[2]
    assert isinstance(p2.plan_id.owner, OperationID)
    assert not isinstance(c2[IOControlKind.UNIT], IOLiteralControl)
    if isinstance(c2[IOControlKind.UNIT], IOExpressionControl):
        assert c2[IOControlKind.UNIT].expression != p2.plan_id.owner.node_id
    assert isinstance(c2[IOControlKind.FORMAT], (IOExpressionControl, IOFormatStringControl))
    if isinstance(c2[IOControlKind.FORMAT], IOExpressionControl):
        assert c2[IOControlKind.FORMAT].expression != p2.plan_id.owner.node_id

    # 4. write(6, *) x
    p3, c3 = plans[3]
    assert isinstance(p3.plan_id.owner, OperationID)
    assert isinstance(c3[IOControlKind.UNIT], (IOIntegerControl, IOExpressionControl))
    assert not isinstance(c3[IOControlKind.UNIT], IOLiteralControl)
    if isinstance(c3[IOControlKind.UNIT], IOExpressionControl):
        assert c3[IOControlKind.UNIT].expression != p3.plan_id.owner.node_id
    assert isinstance(c3[IOControlKind.FORMAT], IOStarControl)

    # 5. inquire(file='a.txt', exist=ex)
    _, c4 = plans[4]
    assert isinstance(c4[IOControlKind.UNIT], IODefaultControl)
    assert isinstance(c4[IOControlKind.FORMAT], IODefaultControl)
    assert cpp


def test_bound_validation_rejects_stmt_placeholder_io_controls(tmp_path: Path) -> None:
    ctx, _ = _compile_io(
        tmp_path,
        "program p\n  write(*, *) 1\nend program p\n",
    )
    bp = ctx.bound_program
    assert bp is not None
    io_pair = next((pid, pl) for pid, pl in bp.operations if isinstance(pl, IOPlan))
    pid, io_plan = io_pair
    assert isinstance(pid.owner, OperationID)
    stmt_nid = pid.owner.node_id

    for bad_val in (
        IOLiteralControl(literal=stmt_nid),
        IOExpressionControl(expression=stmt_nid),
        IOFormatStringControl(text=""),
    ):
        bad_gv = GuardedValue(
            domain=io_plan.guard,
            cases=(GuardedCase(io_plan.guard, IOControl(kind=IOControlKind.UNIT, value=bad_val), ()),),
            missing=io_plan.controls[0].missing,
            conflict=io_plan.controls[0].conflict,
            unknown=io_plan.controls[0].unknown,
            evidence=(),
        )
        bad_plan = replace(io_plan, controls=(bad_gv, io_plan.controls[1]))
        bad_ops = tuple((pid, bad_plan) if p is pid else (p, pl) for p, pl in bp.operations)
        bad_bp = replace(bp, operations=bad_ops)
        with pytest.raises(BoundValidationError):
            validate_bound_program(bad_bp)
