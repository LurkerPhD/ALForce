"""Same-named procedures across files (top-level external vs module child) must remain distinct.

When ``disnan.f`` defines top-level ``LOGICAL FUNCTION DISNAN`` and
``la_xisnan.F90`` defines ``MODULE LA_XISNAN`` containing ``LOGICAL FUNCTION DISNAN``,
Path A must retain both ``ProcedurePlan`` records (keeping top-level ``disnan_``
separate from module procedure ``disnan`` in ``la_xisnan``), and a caller using
``EXTERNAL DISNAN`` (without ``USE LA_XISNAN``) must bind to the top-level
``disnan_`` and include ``disnan.h`` rather than ``la_xisnan.h``.
"""

from __future__ import annotations

from pathlib import Path

from src.hir.semantic_plans import BoundProcedureTarget, CallPlan, ProcedurePlan
from src.hir.semantic_values import FileID
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def test_several_definers_keep_top_level_and_module_child_distinct(tmp_path: Path) -> None:
    disnan_f = tmp_path / "disnan.f"
    disnan_f.write_text(
        "      logical function disnan(x)\n"
        "      real x\n"
        "      disnan = x .ne. x\n"
        "      end\n",
        encoding="utf-8",
    )
    la_xisnan_f90 = tmp_path / "la_xisnan.F90"
    la_xisnan_f90.write_text(
        "module la_xisnan\n"
        "contains\n"
        "  logical function disnan(x)\n"
        "    real, intent(in) :: x\n"
        "    disnan = x .ne. x\n"
        "  end function disnan\n"
        "end module la_xisnan\n",
        encoding="utf-8",
    )
    caller_f = tmp_path / "caller.f"
    caller_f.write_text(
        "      subroutine caller(y)\n"
        "      real y\n"
        "      logical disnan\n"
        "      external disnan\n"
        "      if (disnan(y)) y = 0.0\n"
        "      end\n",
        encoding="utf-8",
    )

    files = []
    for path in (disnan_f, la_xisnan_f90, caller_f):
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
    bp = ctx.bound_program
    assert bp is not None

    disnan_plans = [
        plan
        for _, plan in bp.operations
        if isinstance(plan, ProcedurePlan)
        and plan.procedure.scope.file_id in {FileID((str(disnan_f),)), FileID((str(la_xisnan_f90),))}
        and any(np.emitted_name in ("disnan_", "disnan") for np in bp.names_for(plan.procedure))
    ]
    defs = {(plan.procedure.scope.file_id.key[0], plan.module_name) for plan in disnan_plans}
    assert defs == {
        (str(disnan_f), ""),
        (str(la_xisnan_f90), "la_xisnan"),
    }

    caller_fid = FileID((str(caller_f),))
    caller_calls = [
        plan
        for _, plan in bp.operations
        if isinstance(plan, CallPlan)
        and any(
            isinstance(c.value.target, BoundProcedureTarget)
            and any(
                "disnan" in np.emitted_name.lower()
                for np in bp.names_for(c.value.target.entity)
            )
            for c in plan.variant.cases
        )
    ]
    assert len(caller_calls) == 1
    target = caller_calls[0].variant.cases[0].value.target
    assert isinstance(target, BoundProcedureTarget)
    assert target.entity.scope.file_id == FileID((str(disnan_f),))

    caller_export = next(exp for _, exp in bp.exports if exp.owner.file_id == caller_fid)
    assert FileID((str(disnan_f),)) in caller_export.header_dependencies
    assert FileID((str(la_xisnan_f90),)) not in caller_export.header_dependencies

    caller_cpp = ctx._emitted[str(caller_f)]["cpp"]
    assert '#include "disnan.h"' in caller_cpp
    assert '#include "la_xisnan.h"' not in caller_cpp
    assert "F2C_ABI_PROC(disnan)(" in caller_cpp
    assert "__la_xisnan_MOD_disnan" not in caller_cpp
