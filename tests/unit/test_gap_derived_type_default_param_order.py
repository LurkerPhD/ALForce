"""PARAMETER evaluation order through a derived-type component default initializer.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/io/constants.f90
    (``type(enum_codata), parameter :: codata = enum_codata()`` whose component
    default ``h = planck_constant`` references a PARAMETER from
    ``mctc_io_codata2018``)
  - .../io/convert.f90 (``real(wp), parameter :: hbar = codata%h/(...)``)
  - .../data/atomicrad.f90 (an extra file in the same batch whose module use
    changes scope discovery order, exposing the missing evaluation dependency)

When the module that USE-associates the parameterized derived-type object is
seen before the module that defines it, parameter evaluation is scheduled in
discovery order.  A PARAMETER initializer that references a component of a
derived-type PARAMETER constant (``x%v``) needs the component default
initializer's PARAMETER (``p``) solved first, but that dependency is not part
of the dependency graph, so ``p`` is still unresolved and the outer PARAMETER
is rejected with

    [R2] PARAMETER 'y' initializer is not constant across its guard

The same source converts cleanly in the opposite order.  Fortran allows the
modules in separate files regardless of the order the files are handed to the
compiler (gfortran builds the dependency order).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

PROVIDER_SRC = """\
module defs_mod
  implicit none
  integer, parameter :: p = 2
  type :: t
    integer :: v = p
  end type t
  type(t), parameter :: x = t()
end module defs_mod
"""

CONSUMER_SRC = """\
module user_mod
  use defs_mod, only : x
  implicit none
  integer, parameter :: y = x%v
end module user_mod
"""


def _run_pipeline(tmp_path: Path, ordered_files: list[tuple[str, str]]) -> tuple[bool, int, list[str]]:
    parsed = []
    for name, source in ordered_files:
        path = tmp_path / name
        path.write_text(source, encoding="utf-8")
        result = parse_source_file(path, include_dirs=[str(tmp_path)])
        assert result["status"] == "ok", result.get("errors")
        parsed.append(result)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(
        ctx, {"step": "parse", "files": parsed}, fail_fast=False,
    )
    errors = [str(d) for d in res.diagnostics.errors()]
    units = len(getattr(ctx, "_cpp_units", None) or [])
    return res.ok, units, errors


@pytest.mark.parametrize("consumer_first", [True, False])
def test_derived_type_default_parameter_usable_in_cross_module_parameter(
    tmp_path: Path, consumer_first: bool,
) -> None:
    ordered = (
        [("a_user.f90", CONSUMER_SRC), ("z_defs.f90", PROVIDER_SRC)]
        if consumer_first
        else [("z_defs.f90", PROVIDER_SRC), ("a_user.f90", CONSUMER_SRC)]
    )
    ok, units, errors = _run_pipeline(tmp_path, ordered)
    assert ok, errors
    assert units == 2, errors
