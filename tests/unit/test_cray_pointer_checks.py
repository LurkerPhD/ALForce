"""Unit tests for Cray pointer semantic checks and lowering in Path A.

Verifies semantic analysis in SemanticSolvePass (pointer must be scalar INTEGER
of any kind; pointee must not be initialized, ALLOCATABLE, TARGET, SAVE, or in
COMMON/EQUIVALENCE) and end-to-end StoragePlan / CppIR lowering.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.hir.semantic_values import StorageID, StorageKind
from src.lowering.bound_array import cray_pointee_info
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _run_cray(tmp_path: Path, stem: str, source: str):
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
    cpp = ctx._emitted[str(src)]["cpp"] if (ctx._emitted and str(src) in ctx._emitted) else ""
    return ctx, res, cpp


def _error_codes(res) -> set[str]:
    return {d.code for d in res.diagnostics.errors()}


class TestCrayPointerChecks:
    def test_valid_pointer_no_error(self, tmp_path: Path) -> None:
        _ctx, res, _cpp = _run_cray(
            tmp_path,
            "cray_ok",
            """\
program p
  integer(8) :: ptr
  real :: a(10)
  pointer (ptr, a)
  ptr = 0
end program p
""",
        )
        assert res.ok, res.diagnostics.errors()

    def test_pointer_declared_real_errors(self, tmp_path: Path) -> None:
        _ctx, res, _cpp = _run_cray(
            tmp_path,
            "cray_real_ptr",
            """\
program p
  real :: ptr
  real :: a(10)
  pointer (ptr, a)
end program p
""",
        )
        assert not res.ok
        assert "E_STORAGE_CONFLICT" in _error_codes(res)

    @pytest.mark.parametrize("kind", [1, 2, 4, 8])
    def test_pointer_declared_integer_kinds_no_error(self, tmp_path: Path, kind: int) -> None:
        """Every INTEGER kind satisfies the Cray pointer integer requirement."""
        _ctx, res, _cpp = _run_cray(
            tmp_path,
            f"cray_ik_{kind}",
            f"""\
program p
  integer({kind}) :: ptr
  real :: a(10)
  pointer (ptr, a)
  ptr = 0
end program p
""",
        )
        assert res.ok, res.diagnostics.errors()

    def test_pointer_array_errors(self, tmp_path: Path) -> None:
        _ctx, res, _cpp = _run_cray(
            tmp_path,
            "cray_arr_ptr",
            """\
program p
  integer(8) :: ptr(10)
  real :: a(10)
  pointer (ptr, a)
end program p
""",
        )
        assert not res.ok
        assert "E_STORAGE_CONFLICT" in _error_codes(res)

    def test_pointee_initialized_errors(self, tmp_path: Path) -> None:
        _ctx, res, _cpp = _run_cray(
            tmp_path,
            "cray_ptee_init",
            """\
program p
  integer(8) :: ptr
  real :: a = 5.0
  pointer (ptr, a)
end program p
""",
        )
        assert not res.ok
        assert "E_STORAGE_CONFLICT" in _error_codes(res)

    def test_pointee_allocatable_errors(self, tmp_path: Path) -> None:
        _ctx, res, _cpp = _run_cray(
            tmp_path,
            "cray_ptee_alloc",
            """\
program p
  integer(8) :: ptr
  real, allocatable :: a(:)
  pointer (ptr, a)
end program p
""",
        )
        assert not res.ok
        assert "E_STORAGE_CONFLICT" in _error_codes(res)

    def test_pointee_target_errors(self, tmp_path: Path) -> None:
        _ctx, res, _cpp = _run_cray(
            tmp_path,
            "cray_ptee_target",
            """\
program p
  integer(8) :: ptr
  real, target :: a(10)
  pointer (ptr, a)
end program p
""",
        )
        assert not res.ok
        assert "E_STORAGE_CONFLICT" in _error_codes(res)


class TestCrayPointerEndToEnd:
    def test_storage_plan_and_lowering_emit_live_pointer_dereference(self, tmp_path: Path) -> None:
        ctx, res, cpp = _run_cray(
            tmp_path,
            "cray_e2e",
            """\
program p
  integer :: ptr
  real :: a(4), buf(4)
  pointer (ptr, a)
  ptr = loc(buf)
  a(1) = 42.0
end program p
""",
        )
        assert res.ok, res.diagnostics.errors()
        bp = ctx.bound_program
        assert bp is not None
        a_ent = next(
            ent for ent in bp.entities
            if any(np.emitted_name.lower() == "a" for np in bp.names_for(ent.entity_id))
        )
        ptr_ent = next(
            ent for ent in bp.entities
            if any(np.emitted_name.lower() == "ptr" for np in bp.names_for(ent.entity_id))
        )
        assert any(
            isinstance(sc.value, StorageID) and sc.value.kind is StorageKind.CRAY_POINTEE
            for sc in a_ent.declarations[0].storage.cases
        )
        info = cray_pointee_info(bp, a_ent.entity_id)
        assert info is not None
        assert info[0] == ptr_ent.entity_id
        assert any(sp.storage_id.kind is StorageKind.CRAY_POINTEE for sp in bp.storage)
        assert "f2c_i8 ptr" in cpp
        assert "static_cast<uintptr_t>(ptr)" in cpp

    def test_loc_and_slice_of_cray_pointee_array(self, tmp_path: Path) -> None:
        """``LOC(a)`` lowers to pointer address and ``a(1:3, icut, md)`` slices the Cray view."""
        _ctx, res, cpp = _run_cray(
            tmp_path,
            "cray_loc_slice",
            """\
program p
  integer*8 :: ptr, addr
  integer :: icut, md
  real*8 :: uvect(3), a(3, 10, *)
  pointer (ptr, a)
  icut = 1
  md = 1
  addr = loc(a)
  uvect(1:3) = a(1:3, icut, md)
end program p
""",
        )
        assert res.ok, res.diagnostics.errors()
        assert "f2c::loc(reinterpret_cast<void*>(static_cast<uintptr_t>(ptr)))" in cpp
        assert "reinterpret_cast<f2c_r8*>(static_cast<uintptr_t>(ptr))" in cpp
        assert "({1, 3}, icut, md)" in cpp
