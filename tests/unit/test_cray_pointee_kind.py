"""Cray pointee classification in Path A: a Cray pointee is a PROCEDURE only when EXTERNAL.

Preserves the semantic invariants for Cray pointee shapes:
  ``pointer (fnptr, fnpte)`` + ``integer, external :: fnpte`` -> procedure pointee.
  ``pointer (iptr1, dpte1)`` + ``type(drvd) dpte1(n)``       -> array pointee, runtime n.
  ``pointer (iptr,  var)``   + ``real var``                  -> scalar pointee.
  ``pointer (pp,    arr(3))``                                -> array pointee by statement.
"""

from __future__ import annotations

from pathlib import Path

from src.hir.bound_program import BoundProgram
from src.hir.semantic_plans import NoShape, ShapeSpec
from src.hir.semantic_values import EntityKind, StorageID, StorageKind
from src.lowering.bound_array import cray_pointee_info
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _compile_unit(tmp_path: Path, stem: str, source: str) -> tuple[BoundProgram, str]:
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
    assert ctx.bound_program is not None
    assert ctx._emitted and str(src) in ctx._emitted
    return ctx.bound_program, ctx._emitted[str(src)]["cpp"]


def _find_entity(bp: BoundProgram, name: str):
    target = name.lower()
    for ent in bp.entities:
        if any(np.emitted_name.lower() == target for np in bp.names_for(ent.entity_id)):
            return ent
    raise AssertionError(f"entity {name!r} not found in BoundProgram")


def test_external_pointee_is_a_procedure(tmp_path: Path) -> None:
    bp, cpp = _compile_unit(
        tmp_path,
        "cray_proc",
        """\
subroutine sub(fnptr)
  integer(8) :: fnptr
  integer, external :: fnpte
  pointer (fnptr, fnpte)
  integer :: res
  res = fnpte(1)
end subroutine sub
""",
    )
    ent = _find_entity(bp, "fnpte")
    assert any(rc.value.external for d in ent.declarations for rc in d.role.cases)
    assert cray_pointee_info(bp, ent.entity_id) is not None
    assert "reinterpret_cast<f2c_i4(*)(void*)>(reinterpret_cast<void*>(fnptr))" in cpp


def test_pointee_with_a_run_time_extent_is_not_a_procedure(tmp_path: Path) -> None:
    """Regression: ``type(drvd) dpte1(n)`` has a runtime bound, not a procedure."""
    bp, cpp = _compile_unit(
        tmp_path,
        "cray_runtime_dim",
        """\
subroutine sub(iptr1, n)
  type :: drvd
    integer :: x
  end type drvd
  integer :: n
  integer(8) :: iptr1
  type(drvd) :: dpte1(n)
  pointer (iptr1, dpte1)
  dpte1(1)%x = 7
end subroutine sub
""",
    )
    ent = _find_entity(bp, "dpte1")
    assert ent.entity_id.kind is EntityKind.DATA
    assert not any(rc.value.external for d in ent.declarations for rc in d.role.cases)
    assert any(
        isinstance(sc.value, StorageID) and sc.value.kind is StorageKind.CRAY_POINTEE
        for d in ent.declarations
        for sc in d.storage.cases
    )
    shape = ent.declarations[0].shape.cases[0].value
    assert isinstance(shape, ShapeSpec) and len(shape.dimensions) == 1
    assert cray_pointee_info(bp, ent.entity_id) is not None
    assert "static_cast<uintptr_t>(iptr1)" in cpp


def test_literal_extent_pointee_is_not_a_procedure(tmp_path: Path) -> None:
    bp, cpp = _compile_unit(
        tmp_path,
        "cray_lit_dim",
        """\
subroutine sub(pp)
  integer(8) :: pp
  real :: arr
  pointer (pp, arr(3))
  arr(2) = 1.5
end subroutine sub
""",
    )
    ent = _find_entity(bp, "arr")
    assert ent.entity_id.kind is EntityKind.DATA
    assert not any(rc.value.external for d in ent.declarations for rc in d.role.cases)
    shape = ent.declarations[0].shape.cases[0].value
    assert isinstance(shape, ShapeSpec) and len(shape.dimensions) == 1
    assert shape.dimensions[0].upper_value.cases[0].value == 3
    assert cray_pointee_info(bp, ent.entity_id) is not None
    assert "static_cast<uintptr_t>(pp)" in cpp


def test_bare_scalar_pointee_is_not_a_procedure(tmp_path: Path) -> None:
    bp, cpp = _compile_unit(
        tmp_path,
        "cray_scalar",
        """\
subroutine sub(iptr)
  integer(8) :: iptr
  real :: var
  pointer (iptr, var)
  var = 3.25
end subroutine sub
""",
    )
    ent = _find_entity(bp, "var")
    assert ent.entity_id.kind is EntityKind.DATA
    assert not any(rc.value.external for d in ent.declarations for rc in d.role.cases)
    shape = ent.declarations[0].shape.cases[0].value
    assert isinstance(shape, NoShape)
    assert cray_pointee_info(bp, ent.entity_id) is not None
    assert "static_cast<uintptr_t>(iptr)" in cpp


def test_a_non_pointee_is_never_a_cray_pointee(tmp_path: Path) -> None:
    """An ordinary EXTERNAL function is never classified as a Cray pointee."""
    bp, cpp = _compile_unit(
        tmp_path,
        "non_cray_ext",
        """\
subroutine sub()
  integer, external :: f
  integer :: y
  y = f(1)
end subroutine sub
""",
    )
    ent = _find_entity(bp, "f")
    assert any(rc.value.external for d in ent.declarations for rc in d.role.cases)
    assert cray_pointee_info(bp, ent.entity_id) is None
    assert "F2C_ABI_PROC(f)(" in cpp


def test_assumed_size_pointee_is_data_not_procedure(tmp_path: Path) -> None:
    """``real arr(*)`` has no upper bound but is still an array Cray pointee."""
    bp, cpp = _compile_unit(
        tmp_path,
        "cray_assumed_size",
        """\
subroutine sub(pp)
  integer(8) :: pp
  real :: arr(*)
  pointer (pp, arr)
  arr(1) = 2.0
end subroutine sub
""",
    )
    ent = _find_entity(bp, "arr")
    assert ent.entity_id.kind is EntityKind.DATA
    assert not any(rc.value.external for d in ent.declarations for rc in d.role.cases)
    shape = ent.declarations[0].shape.cases[0].value
    assert isinstance(shape, ShapeSpec) and len(shape.dimensions) == 1
    assert not shape.dimensions[0].upper_value.cases
    assert cray_pointee_info(bp, ent.entity_id) is not None
    assert "static_cast<uintptr_t>(pp)" in cpp
