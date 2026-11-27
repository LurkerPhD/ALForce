"""Discriminating variant of the STAT-slot gap: multi-target
``ALLOCATE(a(3), b(5), STAT=ierr)`` must follow the Fortran stop-on-first-error
rule: the second assignment must be guarded by ``if (ierr == 0)``.
"""

from __future__ import annotations

from pathlib import Path

from src.cpp_ir.expressions import CppBinaryOp
from src.cpp_ir.nodes import CppExprStmt, CppIf
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _render(expr) -> str:
    try:
        return expr.render()
    except Exception:
        return repr(expr)


class TestAllocateStatSlotVariant:
    def test_multi_target_stat_guard_after_first(self, tmp_path: Path) -> None:
        """The second resize must be guarded by ``if (ierr == 0)``."""
        src = tmp_path / "gapallocstatvariant.f90"
        src.write_text(
            """\
subroutine gapallocstatvariant()
  integer, allocatable :: a(:), b(:)
  integer :: ierr
  allocate(a(3), b(5), stat=ierr)
end subroutine gapallocstatvariant
""",
            encoding="utf-8",
        )
        pre = _build_preproc_file_record(
            {"id": "gapallocstatvariant", "path": str(src), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config({
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        })
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, res.diagnostics.errors()

        fn = ctx._cpp_units[0].extern_c_blocks[0].functions[0]
        alloc_assigns = [
            s for s in fn.body
            if isinstance(s, CppExprStmt)
            and isinstance(s.expr_obj, CppBinaryOp)
            and "=" in s.expr_obj.op
            and _render(s.expr_obj.left).strip().lower() == "ierr"
            and "a.resize(3)" in _render(s.expr_obj.right)
        ]
        assert len(alloc_assigns) == 1, f"expected first target 'ierr = (... a.resize(3))'; body={fn.body}"

        guards = [s for s in fn.body if isinstance(s, CppIf)]
        assert len(guards) == 1, f"expected 'if (ierr == 0)' guard for second target; body={fn.body}"
        guard = guards[0]
        cond = guard.cond_obj
        assert isinstance(cond, CppBinaryOp) and cond.op.strip() == "=="
        assert _render(cond.left).strip().lower() == "ierr"
        inner = guard.then_body[0]
        assert isinstance(inner, CppExprStmt) and isinstance(inner.expr_obj, CppBinaryOp)
        assert _render(inner.expr_obj.left).strip().lower() == "ierr"
        assert "b.resize(5)" in _render(inner.expr_obj.right)
