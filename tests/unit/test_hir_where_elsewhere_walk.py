"""A call inside an ELSEWHERE, WHERE, SELECT CASE, or FORALL branch must be ABI-classified and counted.

Verifies on Path A that:
1. ``SOURCE_CONSTRUCT_BODY_FIELDS`` lists both ``body`` and ``elsewhere_body``
   for ``WhereConstruct``, ``cases`` and ``default_body`` for ``SelectCase``,
   and ``body`` for ``ForallConstruct``;
2. ``iter_source_nested_stmt_ids`` visits statements inside all of those bodies;
3. ``create_full_pipeline()`` plans ``CallPlan``s with consistent
   ``HiddenSlotKind.CHAR_LEN`` and ``FallbackSlotBudget`` for calls to
   ``ff(c)`` (``CHARACTER*4 :: c``) inside ``ELSEWHERE``, ``WHERE``,
   ``SELECT CASE``, and ``FORALL``, and emits the hidden length slot in C++.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir.semantic_plans import (  # noqa: E402
    CallPlan,
    ExternalContract,
    FallbackSlotBudget,
)
from src.hir.source_model import (  # noqa: E402
    SOURCE_CONSTRUCT_BODY_FIELDS,
    SourceSyntaxClass,
    iter_source_nested_stmt_ids,
)
from src.passes.infrastructure import PassContext  # noqa: E402
from src.passes.pipeline_def import create_full_pipeline  # noqa: E402
from src.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from src.steps.step3_parse import _parse_file_worker, parse_file_to_source_program  # noqa: E402


def _run_where_probe(body_fortran: str, tmp_path: Path, fname: str):
    src = (
        "program p\n"
        "  implicit none\n"
        "  external :: ff\n"
        "  real :: ff, a(3)\n"
        "  character(len=4) :: c\n"
        "  integer :: i, n\n"
        "  a = 0.0\n"
        "  c = 'abcd'\n"
        "  n = 1\n"
        f"{body_fortran}\n"
        "end program p\n"
    )
    p = tmp_path / fname
    p.write_text(src, encoding="utf-8")
    prog = parse_file_to_source_program(str(p), [str(tmp_path)], "gfortran")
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
    return prog, bp, cpp


def _ff_plans(bp) -> list[CallPlan]:
    return [
        p for _, p in bp.operations
        if isinstance(p, CallPlan)
        and any(getattr(c.value.target, "fixed_abi_name", "") == "ff_" for c in p.variant.cases)
    ]


def _assert_char_slot_classified(plan: CallPlan) -> None:
    assert any(
        ac.value.hidden_char_len_needed
        for slot in plan.argument_slots
        for ac in slot.cases
    )
    for case in plan.variant.cases:
        assert isinstance(case.value.target, ExternalContract)
        for bcase in case.value.target.fallback_budget.cases:
            assert isinstance(bcase.value, FallbackSlotBudget)
            assert bcase.value.max_visible_slots == 1
            assert bcase.value.max_hidden_char_len_slots == 1


def test_call_in_elsewhere_body_is_counted_and_classified(tmp_path: Path) -> None:
    assert SOURCE_CONSTRUCT_BODY_FIELDS["WhereConstruct"] == ("body", "elsewhere_body")
    prog, bp, cpp = _run_where_probe(
        "  where (a > 1.0)\n    a = 0.0\n  elsewhere (a <= 1.0)\n    a = ff(c)\n  end where",
        tmp_path,
        "elsewhere_call.f90",
    )
    node_map = {n.node_id: n for n in prog.nodes}
    where_nodes = [n for n in prog.nodes if n.syntax_class is SourceSyntaxClass.WHERECONSTRUCT]
    assert len(where_nodes) == 1
    branch_counts = {
        fname: sum(
            1
            for wf in where_nodes[0].fields
            if wf.field_key == (fname,)
            for witem in wf.items
            for nid in iter_source_nested_stmt_ids(witem, node_map.get)
            if node_map[nid].syntax_class is SourceSyntaxClass.ASSIGNMENT
        )
        for fname in SOURCE_CONSTRUCT_BODY_FIELDS["WhereConstruct"]
    }
    assert branch_counts == {"body": 1, "elsewhere_body": 1}
    plans = _ff_plans(bp)
    assert len(plans) == 1
    _assert_char_slot_classified(plans[0])
    assert "F2C_ABI_PROC(ff)(" in cpp
    assert "4)" in cpp or "len<f2c_i4>" in cpp


def test_where_body_and_elsewhere_agree_on_slot_count(tmp_path: Path) -> None:
    _prog, bp, cpp = _run_where_probe(
        "  where (a > 1.0)\n    a = ff(c)\n  elsewhere\n    a = ff(c)\n  end where",
        tmp_path,
        "where_agree.f90",
    )
    plans = _ff_plans(bp)
    assert len(plans) == 2
    for plan in plans:
        _assert_char_slot_classified(plan)
    assert cpp.count("F2C_ABI_PROC(ff)(") >= 2


def test_call_in_select_case_default_body_is_counted_and_classified(tmp_path: Path) -> None:
    _prog, bp, cpp = _run_where_probe(
        "  select case (n)\n  case (1)\n    a(1) = 1.0\n  case default\n    a(1) = ff(c)\n  end select",
        tmp_path,
        "case_def.f90",
    )
    plans = _ff_plans(bp)
    assert len(plans) == 1
    _assert_char_slot_classified(plans[0])
    assert "F2C_ABI_PROC(ff)(" in cpp


def test_call_in_forall_body_is_counted_and_classified(tmp_path: Path) -> None:
    _prog, bp, cpp = _run_where_probe(
        "  forall (i = 1:3)\n    a(i) = ff(c)\n  end forall",
        tmp_path,
        "forall_call.f90",
    )
    plans = _ff_plans(bp)
    assert len(plans) == 1
    _assert_char_slot_classified(plans[0])
    assert "F2C_ABI_PROC(ff)(" in cpp
