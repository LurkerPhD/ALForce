"""Regression: ``DEALLOCATE(..., STAT=ierr)`` must write the status variable.

Round-24 audit, finding F-7:
- ``DEALLOCATE(b, STAT=ierr)`` must assign ``ierr = b.deallocate();``.
- Without ``STAT=``, no status assignment is emitted and ``deallocate()`` remains.
- Multi-target ``DEALLOCATE(b, c, STAT=ierr)`` guards subsequent targets with ``if (ierr == 0)``.
- Component target ``DEALLOCATE(p(1)%a, STAT=ierr)`` also writes ``ierr``.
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


def _compile_sub(tmp_path: Path, stem: str, source: str):
    src = tmp_path / f"{stem}.f90"
    src.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": stem, "path": str(src), "flags": {}},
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
    cpp = ctx._emitted[str(src)]["cpp"]
    return fn.body, cpp


def _stat_assigns(stmts):
    out = []
    for s in stmts or []:
        if isinstance(s, CppExprStmt) and isinstance(s.expr_obj, CppBinaryOp):
            if "=" in s.expr_obj.op and _render(s.expr_obj.left).strip().lower() == "ierr":
                out.append(s)
    return out


def test_deallocate_stat_is_written(tmp_path: Path) -> None:
    """``DEALLOCATE(b, STAT=ierr)`` must write ``ierr``."""
    stmts, cpp = _compile_sub(
        tmp_path,
        "dealloc_stat",
        """\
subroutine gapdeallocstat()
  integer, allocatable :: b(:)
  integer :: ierr
  allocate(b(2))
  deallocate(b, stat=ierr)
end subroutine gapdeallocstat
""",
    )
    assigns = _stat_assigns(stmts)
    assert assigns, f"expected ierr assignment for DEALLOCATE(..., STAT=ierr), got:\n{cpp}"
    assert any("deallocate" in _render(s.expr_obj.right) for s in assigns), cpp


def test_the_deallocate_call_is_still_emitted(tmp_path: Path) -> None:
    """The assignment must not replace the deallocation itself."""
    _stmts, cpp = _compile_sub(
        tmp_path,
        "dealloc_call",
        """\
subroutine gapdeallocstat()
  integer, allocatable :: b(:)
  integer :: ierr
  allocate(b(2))
  deallocate(b, stat=ierr)
end subroutine gapdeallocstat
""",
    )
    assert "b.deallocate()" in cpp


def test_no_stat_means_no_assignment(tmp_path: Path) -> None:
    """Without ``STAT=`` there is no assignment to ``ierr``."""
    stmts, cpp = _compile_sub(
        tmp_path,
        "dealloc_no_stat",
        """\
subroutine gapdeallocstat()
  integer, allocatable :: b(:)
  integer :: ierr
  ierr = 5
  allocate(b(2))
  deallocate(b)
end subroutine gapdeallocstat
""",
    )
    dealloc_assigns = [
        s for s in _stat_assigns(stmts)
        if "deallocate" in _render(s.expr_obj.right)
    ]
    assert not dealloc_assigns, cpp
    assert "b.deallocate();" in cpp


def test_second_target_is_guarded_by_the_first_status(tmp_path: Path) -> None:
    """Multi-target ``DEALLOCATE`` guards target 2 with ``if (ierr == 0)``."""
    stmts, cpp = _compile_sub(
        tmp_path,
        "dealloc_multi",
        """\
subroutine gapdeallocstat()
  integer, allocatable :: b(:), c(:)
  integer :: ierr
  allocate(b(2), c(2))
  deallocate(b, c, stat=ierr)
end subroutine gapdeallocstat
""",
    )
    guards = [s for s in stmts if isinstance(s, CppIf)]
    assert guards, f"second target not guarded by if (ierr == 0):\n{cpp}"
    assert _render(guards[0].cond_obj).strip().lower() == "ierr == 0"
    inner = guards[0].then_body[0]
    assert isinstance(inner, CppExprStmt) and isinstance(inner.expr_obj, CppBinaryOp)
    assert _render(inner.expr_obj.left).strip().lower() == "ierr"
    assert "c.deallocate()" in _render(inner.expr_obj.right)


def test_stat_is_written_even_for_a_member_chain_target(tmp_path: Path) -> None:
    """A component target ``DEALLOCATE(p(1)%a, STAT=ierr)`` must write ``ierr``."""
    stmts, cpp = _compile_sub(
        tmp_path,
        "dealloc_member",
        """\
subroutine gapdeallocstat()
  type :: box
    integer, allocatable :: a(:)
  end type box
  type(box) :: p(2)
  integer :: ierr
  allocate(p(1)%a(2))
  deallocate(p(1)%a, stat=ierr)
end subroutine gapdeallocstat
""",
    )
    assigns = _stat_assigns(stmts)
    assert assigns, f"member-chain DEALLOCATE target wrote no status:\n{cpp}"
    assert any("deallocate" in _render(s.expr_obj.right) for s in assigns), cpp
