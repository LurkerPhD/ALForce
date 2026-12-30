"""A call inside an I/O statement must be ABI-classified and counted like any other call.

Verifies on Path A (``create_full_pipeline()``) that:
1. ``PRINT *, FF(C)`` (``CHARACTER*4 :: C``) builds both an ``IOPlan`` and a
   ``CallPlan`` whose ``ExternalContract.fallback_budget`` reserves 1 visible
   slot and 1 hidden length slot, and emits the hidden length ``4`` in C++;
2. ``WRITE(6, FMT(C))`` classifies and counts the call in ``fmt_expr``;
3. ``X = FF(C)`` and ``PRINT *, FF(C)`` agree on ``ff``'s ABI signature and
   slot count;
4. Assignment RHS, array subscript, and binary-operator operand contexts
   continue to emit the hidden CHARACTER length slot.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.hir.semantic_plans import (  # noqa: E402
    CallPlan,
    ExternalContract,
    FallbackSlotBudget,
    IOPlan,
)
from alforce.passes.infrastructure import PassContext  # noqa: E402
from alforce.passes.pipeline_def import create_full_pipeline  # noqa: E402
from alforce.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from alforce.steps.step3_parse import _parse_file_worker  # noqa: E402


def _run_io_probe(body_fortran: str, tmp_path: Path, fname: str):
    src = (
        "program p\n"
        "  implicit none\n"
        "  external :: ff, fmtf\n"
        "  real :: ff, x\n"
        "  character(len=10) :: fmtf\n"
        "  character(len=4) :: c\n"
        "  integer :: a(4)\n"
        "  c = 'abcd'\n"
        "  a = 1\n"
        f"{body_fortran}\n"
        "end program p\n"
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
    cpp = ctx._emitted[str(p)]["cpp"]
    return bp, cpp


def _call_plans_for(bp, abi_name: str) -> list[CallPlan]:
    return [
        p for _, p in bp.operations
        if isinstance(p, CallPlan)
        and any(getattr(c.value.target, "fixed_abi_name", "") == abi_name for c in p.variant.cases)
    ]


def _assert_single_char_arg_budget(plan: CallPlan) -> None:
    assert any(
        ac.value.hidden_char_len_needed
        for slot in plan.argument_slots
        for ac in slot.cases
    )
    for case in plan.variant.cases:
        variant = case.value
        target = variant.target
        assert isinstance(target, ExternalContract)
        for bcase in target.fallback_budget.cases:
            budget = bcase.value
            assert isinstance(budget, FallbackSlotBudget)
            assert budget.max_visible_slots == 1
            assert budget.max_hidden_char_len_slots == 1


def test_io_list_call_is_counted_and_classified(tmp_path: Path) -> None:
    bp, cpp = _run_io_probe("  print *, ff(c)", tmp_path, "io_list.f90")
    assert any(isinstance(p, IOPlan) for _, p in bp.operations)
    plans = _call_plans_for(bp, "ff_")
    assert len(plans) == 1
    _assert_single_char_arg_budget(plans[0])
    assert "F2C_ABI_PROC(ff)(" in cpp
    assert "_f2c_len_arg_0" in cpp or "4)" in cpp or "len<f2c_i4>" in cpp


def test_fmt_expr_call_is_counted_and_classified(tmp_path: Path) -> None:
    bp, cpp = _run_io_probe("  write(6, fmtf(c)) 1", tmp_path, "io_fmt.f90")
    assert any(isinstance(p, IOPlan) for _, p in bp.operations)
    plans = _call_plans_for(bp, "fmtf_")
    assert len(plans) == 1
    assert any(
        ac.value.hidden_char_len_needed
        for slot in plans[0].argument_slots
        for ac in slot.cases
    )
    assert "F2C_ABI_PROC(fmtf)(" in cpp


def test_an_io_list_call_and_an_assignment_call_agree(tmp_path: Path) -> None:
    bp, cpp = _run_io_probe(
        "  x = ff(c)\n  print *, ff(c)",
        tmp_path,
        "io_agree.f90",
    )
    plans = _call_plans_for(bp, "ff_")
    assert len(plans) == 2
    for plan in plans:
        _assert_single_char_arg_budget(plan)
    assert cpp.count("F2C_ABI_PROC(ff)") >= 2


def test_existing_contexts_are_unaffected(tmp_path: Path) -> None:
    bp, cpp = _run_io_probe(
        "  x = ff(c)\n  x = real(a(int(ff(c))))\n  x = ff(c) + 1.0",
        tmp_path,
        "io_existing.f90",
    )
    plans = _call_plans_for(bp, "ff_")
    assert len(plans) == 3
    for plan in plans:
        _assert_single_char_arg_budget(plan)
    assert "F2C_ABI_PROC(ff)(" in cpp
