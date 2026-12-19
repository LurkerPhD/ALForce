"""Tests for A08: session AbiTarget authority for COMMON, procedures, and poly_bindings."""

from __future__ import annotations

import inspect
from pathlib import Path

from alforce.abi.call_lowering import named_procedure_address
from alforce.hir.semantic_plans import StoragePlan
from alforce.hir.semantic_values import StorageKind
from alforce.lowering._stmt_storage import common_abi_symbol
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


def _compile_with_suffix(tmp_path: Path, name_suffix: str) -> tuple[PassContext, str, str]:
    code = """\
subroutine top_act(this)
  implicit none
  integer, intent(inout) :: this
  this = this + 1
end subroutine top_act

module poly_m
  implicit none
  interface
    subroutine top_act(this)
      integer, intent(inout) :: this
    end subroutine top_act
  end interface
  type :: box_t
    integer :: v = 0
  contains
    procedure, nopass :: ext_bind => top_act
  end type box_t
end module poly_m

subroutine use_common()
  use poly_m
  implicit none
  integer :: x, z
  common /blk/ x
  common // z
  class(box_t), allocatable :: b
  x = 1
  z = 2
end subroutine use_common
"""
    sub = tmp_path / f"suffix_{len(name_suffix)}"
    sub.mkdir(exist_ok=True)
    p = sub / "a08.f90"
    p.write_text(code, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": "a08", "path": str(p), "flags": {}},
        [str(sub)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": name_suffix,
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    emitted = ctx._emitted[str(p)]
    return ctx, emitted["cpp"], emitted.get("h", "")


def test_session_abi_target_controls_common_and_poly_bindings(tmp_path: Path) -> None:
    ctx_us, cpp_us, h_us = _compile_with_suffix(tmp_path, "_")
    ctx_empty, cpp_empty, h_empty = _compile_with_suffix(tmp_path, "")

    bp_us = ctx_us.bound_program
    bp_empty = ctx_empty.bound_program
    assert bp_us is not None and bp_empty is not None

    cb_names_us = {
        sp.common_block_name: sp.common_abi_name
        for sp in bp_us.storage
        if isinstance(sp, StoragePlan) and sp.storage_id.kind is StorageKind.COMMON
    }
    cb_names_empty = {
        sp.common_block_name: sp.common_abi_name
        for sp in bp_empty.storage
        if isinstance(sp, StoragePlan) and sp.storage_id.kind is StorageKind.COMMON
    }
    assert cb_names_us.get("blk") == "blk_"
    assert cb_names_us.get("") == "__BLNK__"
    assert cb_names_empty.get("blk") == "blk"
    assert cb_names_empty.get("") == "__BLNK__"

    assert "char blk_[" in cpp_us
    assert "F2C_COMMON_DEF_blk_" in cpp_us
    assert "char blk[" in cpp_empty
    assert "F2C_COMMON_DEF_blk\n" in cpp_empty
    assert "char blk_[" not in cpp_empty

    assert "top_act_" in h_us or "top_act_" in cpp_us
    assert "&top_act_" not in h_empty


def test_abi_helpers_do_not_import_cpp_ir_emitter() -> None:
    assert "cpp_ir.emitter" not in inspect.getsource(common_abi_symbol)
    assert "cpp_ir.emitter" not in inspect.getsource(named_procedure_address)
