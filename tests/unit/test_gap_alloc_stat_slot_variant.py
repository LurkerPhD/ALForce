"""Discriminating variant of the STAT-slot gap: multi-target
``ALLOCATE(a(3), b(5), STAT=ierr)`` must follow the Fortran stop-on-first-error
rule: the second assignment must be guarded by ``if (ierr == 0)``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.cpp_ir.expressions import CppBinaryOp
from alforce.cpp_ir.nodes import CppExprStmt, CppIf
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry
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
        parsed = parse_file_entry(
            {"id": "gapallocstatvariant", "path": str(src), "flags": {}},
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

        guards = [
            s for s in fn.body
            if isinstance(s, CppIf)
            and isinstance(s.cond_obj, CppBinaryOp)
            and s.cond_obj.op.strip() == "=="
            and _render(s.cond_obj.left).strip().lower() == "ierr"
        ]
        assert len(guards) == 1, f"expected 'if (ierr == 0)' guard for second target; body={fn.body}"
        guard = guards[0]
        inner = guard.then_body[0]
        assert isinstance(inner, CppExprStmt) and isinstance(inner.expr_obj, CppBinaryOp)
        assert _render(inner.expr_obj.left).strip().lower() == "ierr"
        assert "b.resize(5)" in _render(inner.expr_obj.right)
