"""Same-named units in separate files must each keep their own assumed-char markers.

Path A migration of the ``ALAERH_64`` multi-file regression: when multiple
files define ``SUBROUTINE ALAERH_64(PATH, SUBNAM, OPTS)`` with ``CHARACTER*3
PATH`` and ``CHARACTER*(*) SUBNAM, OPTS``, every unit must independently receive
``HiddenSlotKind.CHARACTER_LENGTH`` plans and emit ``f2c::fstring_view`` plus
``_f2c_len_subnam`` / ``_f2c_len_opts`` (never ``f2c::fstring<0>``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.hir.semantic_plans import HiddenSlotKind, ProcedurePlan
from src.hir.semantic_values import AssumedCharacterLength, IntrinsicCategory, IntrinsicTypeExpr
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker

_ALAERH_SOURCE = """\
      SUBROUTINE ALAERH_64(PATH, SUBNAM, OPTS)
      CHARACTER*3 PATH
      CHARACTER*(*) SUBNAM, OPTS
      CALL LSAMEN_64(5, SUBNAM, OPTS)
      END
"""


def _run_same_named_units(tmp_path: Path, tags: str) -> tuple[PassContext, list[Path]]:
    files = []
    paths: list[Path] = []
    for tag in tags:
        p = tmp_path / f"xlintst{tag}_64.f"
        p.write_text(_ALAERH_SOURCE, encoding="utf-8")
        pre = _build_preproc_file_record(
            {"id": p.stem, "path": str(p), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        files.append(parsed)
        paths.append(p)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": files}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    return ctx, paths


def test_every_same_named_unit_is_marked_not_just_the_first(tmp_path: Path) -> None:
    """All 4 same-named ALAERH_64 units receive assumed-char plans and hidden lengths."""
    ctx, paths = _run_same_named_units(tmp_path, "cdsz")
    bp = ctx.bound_program
    assert bp is not None

    proc_plans = [
        plan for _pid, plan in bp.operations
        if isinstance(plan, ProcedurePlan) and plan.fixed_abi_name == "alaerh_64_"
    ]
    assert len(proc_plans) == 4

    for plan in proc_plans:
        hidden_positions = {
            c.value.position
            for hs in plan.hidden_slots
            for c in hs.cases
            if c.value.kind is HiddenSlotKind.CHARACTER_LENGTH
        }
        assert {0, 1, 2} <= hidden_positions

        assumed_positions = {
            c.value.source_position
            for fs in plan.formal_slots
            for c in fs.cases
            if any(
                isinstance(tc.value, IntrinsicTypeExpr)
                and tc.value.category is IntrinsicCategory.CHARACTER
                and isinstance(tc.value.character_length, AssumedCharacterLength)
                for tc in c.value.type.cases
            )
        }
        assert assumed_positions == {1, 2}

    for p in paths:
        cpp = ctx._emitted[str(p)]["cpp"]
        assert "f2c::fstring_view" in cpp, f"{p.name} missing fstring_view:\n{cpp}"
        assert "f2c::fstring<0>" not in cpp, f"{p.name} degraded to fstring<0>:\n{cpp}"
        assert "_f2c_len_subnam" in cpp, f"{p.name} missing _f2c_len_subnam:\n{cpp}"
        assert "_f2c_len_opts" in cpp, f"{p.name} missing _f2c_len_opts:\n{cpp}"


def test_two_same_named_units_report_independent_scope_plans(tmp_path: Path) -> None:
    """Each file's ALAERH_64 owns a distinct ScopeID and ProcedurePlan in BoundProgram."""
    ctx, paths = _run_same_named_units(tmp_path, "ab")
    bp = ctx.bound_program
    assert bp is not None

    plans = [
        plan for _pid, plan in bp.operations
        if isinstance(plan, ProcedurePlan) and plan.fixed_abi_name == "alaerh_64_"
    ]
    assert len(plans) == 2
    assert len({p.owner for p in plans}) == 2
    assert len({p.owner.file_id for p in plans}) == 2
    for p in paths:
        cpp = ctx._emitted[str(p)]["cpp"]
        assert "_f2c_len_subnam" in cpp
        assert "_f2c_len_opts" in cpp


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
