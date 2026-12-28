"""L1-1: Multi-branch guarded array component shape in derived type must not crash lowering.

Provenance:
  - Discovered during P2-4 verification: when a derived type has an explicit-
    shape array component whose bound depends on a ``#ifdef``-guarded
    ``PARAMETER`` (e.g. ``a(-2:n) = 7`` with ``n = 10`` under ``BIG`` and
    ``n = 3`` under ``~BIG``), ``bound_unit.py:_visit_layout`` calls
    ``guarded_case_value_or_none(mc.value.shape, ly.guard, arena)`` which
    raises ``ValueError: expected 1 active guarded case, found 2``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.cpp_ir.emitter import emit_header
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def test_guarded_derived_component_varying_array_shape_lowers(tmp_path: Path) -> None:
    source = """\
module m_guarded_shape
  implicit none
#ifdef BIG
  integer, parameter :: n = 10
#else
  integer, parameter :: n = 3
#endif
  type :: t_box
    integer :: a(-2:n) = 7
  end type t_box
contains
  subroutine init_box(b)
    type(t_box), intent(out) :: b
    b%a(-2) = 99
  end subroutine init_box
end module m_guarded_shape
"""
    src = tmp_path / "guarded_shape.F90"
    src.write_text(source, encoding="utf-8")
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed]}, fail_fast=False,
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    cpp_units = getattr(ctx, "_cpp_units", None) or []
    assert cpp_units, "expected lowered C++ translation units"
    hdr = "\n".join(emit_header(tu) for tu in cpp_units)
    assert "struct t_box" in hdr
    assert "#if" in hdr and "BIG" in hdr
    assert "13, -2" in hdr and "6, -2" in hdr
