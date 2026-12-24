"""DFTB+ dftbp/dftbplus/oldcompat.f90 — derived-type parameter array section member access fails to fold.

Provenance:
  - Trigger stem: ``test/src/dftbp/api/testers/test_ehrenfest`` was isolated by
    ``[transpile-bisect]`` because all error diagnostics in
    ``build_dftbplus/cpp_candidates/.f2c_work/generate.json`` had empty
    ``file``/``line`` attribution.
  - Across the 57 failed files in ``build_dftbplus/f2c_log/pipeline_failed.txt``,
    the full-file ``USE`` graph collapses to 2 independent root failures:
    ``src/dftbp/dftbplus/oldcompat`` and ``src/dftbp/dftb/nonscc``.
    ``test_ehrenfest`` reaches ``oldcompat`` via
    ``test_ehrenfest -> dftbplus -> api -> parser -> oldcompat`` and reaches
    ``nonscc`` via
    ``test_ehrenfest -> dftbplus -> api -> inputdata -> timeprop -> nonscc``.
  - ``build_dftbplus/origin_release/build/src/dftbp/dftbplus/oldcompat.f90:45``
    (``integer, parameter :: parserVersion = maxval(versionMaps(:)%parserVersion)``)
    fails with:
    ``error[E_UNSUP]: [R2] PARAMETER 'parserversion' initializer is not constant across its guard``

Observed failure:
  In ``src/alforce/passes/_const_derived.py:854``,
  ``_eval_derived_const_under_guard`` handles ``ArrayRef`` on a derived-type
  ``PARAMETER`` array only when every subscript is a scalar element index
  (``all(not sp[0] and sp[1] is not None for sp in raw_specs)``) and skips
  range/triplet array sections such as ``versionMaps(:)``.
  Consequently ``_eval_member_const_under_guard`` returns empty for
  ``versionMaps(:)%parserVersion`` (even though whole-array
  ``versionMaps%parserVersion`` folds cleanly), so ``maxval(...)`` cannot be
  folded as a constant PARAMETER initializer.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


_SOURCE = """\
module gap_param_derived_section_member_mod
  implicit none
  type :: TVersionMap
    character(len=4) :: release
    integer :: parserVersion
  end type TVersionMap

  type(TVersionMap), parameter :: versionMaps(*) = [ &
      TVersionMap("26.1", 15), TVersionMap("25.1", 14)]

  integer, parameter :: parserVersion = maxval(versionMaps(:)%parserVersion)
end module gap_param_derived_section_member_mod
"""


def test_derived_param_array_section_member_maxval(tmp_path: Path) -> None:
    src = tmp_path / "gap_param_derived_section_member.f90"
    src.write_text(_SOURCE, encoding="utf-8")

    parsed = parse_file_entry(
        {"id": src.stem, "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "fortran_compiler": "gfortran",
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
    })
    result = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed]}, fail_fast=False
    )
    errors = [(d.code, d.message) for d in result.diagnostics.errors()]
    assert result.ok, errors
