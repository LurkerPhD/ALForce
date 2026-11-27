"""Regression: ``ALLOCATE(..., STAT=ierr)`` must lower the allocation status
into the STAT variable.

Source: benchmarks/MYSTRAN/Source/UTIL/ALLOCATE_MODEL_STUF.f90
Generated C++ must assign the resize() return value into the STAT variable
(``ierr = (..., <target>.resize(...))``) rather than discarding it.
"""

from __future__ import annotations

from pathlib import Path

from src.cpp_ir.expressions import CppBinaryOp
from src.cpp_ir.nodes import CppExprStmt
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _render(expr) -> str:
    try:
        return expr.render()
    except Exception:
        return repr(expr)


def _compile_to_cppir(tmp_path: Path, stem: str, source: str):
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
    assert ctx._cpp_units
    assert ctx._emitted and str(src) in ctx._emitted
    return ctx._cpp_units[0], ctx._emitted[str(src)]["cpp"]


def _stat_assigns(stmts):
    out = []
    for s in stmts or []:
        if isinstance(s, CppExprStmt) and isinstance(s.expr_obj, CppBinaryOp):
            if "=" in s.expr_obj.op and _render(s.expr_obj.left).strip().lower() == "ierr":
                out.append(s)
    return out


class TestAllocateStatSlot:
    def test_stat_var_receives_resize_return_value(self, tmp_path: Path) -> None:
        """``ALLOCATE(x(10), STAT=ierr)`` assigns the resize() status into ``ierr``."""
        tu, cpp = _compile_to_cppir(
            tmp_path,
            "gapallocstat",
            """\
subroutine gapallocstat()
  integer, allocatable :: x(:)
  integer :: ierr
  allocate(x(10), stat=ierr)
end subroutine gapallocstat
""",
        )
        fn = tu.extern_c_blocks[0].functions[0]
        assigns = _stat_assigns(fn.body)
        assert assigns, f"expected ierr assignment in CppIR, got: {cpp}"
        assert any(".resize(10)" in _render(s.expr_obj.right) for s in assigns), cpp

    def test_stat_var_multi_dim_resize(self, tmp_path: Path) -> None:
        """Multi-dim ``ALLOCATE(y(3, 4), STAT=ierr)`` assigns resize(3, 4) into ``ierr``."""
        tu, cpp = _compile_to_cppir(
            tmp_path,
            "gapallocstat2",
            """\
subroutine gapallocstat2()
  integer, allocatable :: y(:,:)
  integer :: ierr
  allocate(y(3, 4), stat=ierr)
end subroutine gapallocstat2
""",
        )
        fn = tu.extern_c_blocks[0].functions[0]
        assigns = _stat_assigns(fn.body)
        assert assigns, f"expected ierr assignment in CppIR, got: {cpp}"
        assert any(".resize(3, 4)" in _render(s.expr_obj.right) for s in assigns), cpp

    def test_stat_var_external_module_var(self, tmp_path: Path) -> None:
        """``ALLOCATE`` of a USE-imported module ALLOCATABLE assigns STAT=ierr."""
        tu, cpp = _compile_to_cppir(
            tmp_path,
            "gapallocstat3",
            """\
module gapmstat
  integer, allocatable :: a(:)
end module gapmstat

subroutine gapallocstat3()
  use gapmstat
  integer :: ierr
  allocate(a(10), stat=ierr)
end subroutine gapallocstat3
""",
        )
        fn = next(f for f in tu.extern_c_blocks[0].functions if "gapallocstat3" in f.name)
        assigns = _stat_assigns(fn.body)
        assert assigns, f"expected ierr assignment in CppIR, got: {cpp}"
        assert any(".resize(10)" in _render(s.expr_obj.right) for s in assigns), cpp
        assert "gapmstat" in cpp
