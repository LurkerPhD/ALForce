"""Cross-file module PARAMETERs with MODEL inquiries must inline cleanly in Path A."""

from __future__ import annotations

from pathlib import Path
import re
import pytest

from src.hir.semantic_values import EntityKind
from src.kind_defaults import _MODEL_BY_TYPE, _MODEL_INQUIRIES
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

MODULE = """\
module LA_CONSTANTS
  implicit none
  integer, parameter :: sp = kind(1.e0)
  real(sp), parameter :: szero = 0.0_sp
  real(sp), parameter :: sone = 1.0_sp
  real(sp), parameter :: stsml = real(radix(0._sp), sp)**ceiling( &
      (minexponent(0._sp) - 1) * 0.5_sp)
  real(sp), parameter :: stbig = real(radix(0._sp), sp)**floor( &
      (maxexponent(0._sp) - digits(0._sp) + 1) * 0.5_sp)
  real(sp), parameter :: sssml = real(radix(0._sp), sp)**( - floor( &
      (minexponent(0._sp) - digits(0._sp)) * 0.5_sp))
  real(sp), parameter :: ssbig = real(radix(0._sp), sp)**( - ceiling( &
      (maxexponent(0._sp) + digits(0._sp) - 1) * 0.5_sp))
end module LA_CONSTANTS
"""

CONSUMER = """\
subroutine SLASSQ( n, x, incx, scale, sumsq )
   use LA_CONSTANTS, &
      only: wp=>sp, zero=>szero, one=>sone, &
            sbig=>ssbig, ssml=>sssml, tbig=>stbig, tsml=>stsml
   implicit none
   integer :: incx, n
   real(wp) :: scale, sumsq
   real(wp) :: x(*)
   integer :: i, ix
   logical :: notbig
   real(wp) :: abig, amed, asml, ax
   notbig = .true.
   asml = zero
   amed = zero
   abig = zero
   ix = 1
   if( incx < 0 ) ix = 1 - (n-1)*incx
   do i = 1, n
      ax = abs(x(ix))
      if (ax > tbig) then
         abig = abig + (ax*sbig)**2
         notbig = .false.
      else if (ax < tsml) then
         if (notbig) asml = asml + (ax*ssml)**2
      else
         amed = amed + ax**2
      end if
      ix = ix + incx
   end do
   if( sumsq > zero ) then
      ax = scale*sqrt( sumsq )
      if (ax > tbig) then
         if (scale > one) then
            scale = scale * sbig
            abig = abig + scale * (scale * sumsq)
         else
            abig = abig + scale * (scale * (sbig * (sbig * sumsq)))
         end if
      else if (ax < tsml) then
         if (notbig) then
            if (scale < one) then
               scale = scale * ssml
               asml = asml + scale * (scale * sumsq)
            else
               asml = asml + scale * (scale * (ssml * (ssml * sumsq)))
            end if
         end if
      else
         amed = amed + scale * (scale * sumsq)
      end if
   end if
   scale = scale * sqrt( abig + amed + asml )
   return
end subroutine SLASSQ
"""


def _fixture(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    (src / "la_constants.f90").write_text(MODULE, encoding="utf-8")
    (src / "slassq.f90").write_text(CONSUMER, encoding="utf-8")
    return src


def _eval_single_file_params(tmp_path: Path, code: str) -> tuple[object, dict[str, object]]:
    src = tmp_path / "model_inq.f90"
    src.write_text(code, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": "model_inq", "path": str(src), "flags": {}},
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
    vals: dict[str, object] = {}
    if ctx.bound_program is not None:
        for ent in ctx.bound_program.entities:
            cv = ctx.bound_program.constant_value(ent.entity_id)
            if cv and cv.cases:
                for np in ctx.bound_program.names_for(ent.entity_id):
                    vals[np.emitted_name] = cv.cases[0].value
    return res, vals


def test_the_imported_constant_set_keeps_every_constant(tmp_path: Path) -> None:
    src = _fixture(tmp_path)
    ctx, res, _ = _run_bound_pipeline(
        src / "slassq.f90",
        fail_fast=False,
        extra_sources=[src / "la_constants.f90"],
    )
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bp = ctx.bound_program
    assert bp is not None

    mod_entities = {}
    for ent in bp.entities:
        eid = ent.entity_id
        if eid.kind is not EntityKind.DATA:
            continue
        for np in bp.names_for(eid):
            if np.module_name.lower() == "la_constants":
                mod_entities[np.emitted_name.lower()] = eid

    expected_orig = {"sbig": "ssbig", "ssml": "sssml", "tbig": "stbig", "tsml": "stsml"}
    for loc, orig in expected_orig.items():
        assert orig in mod_entities, f"missing module parameter {orig!r} for local alias {loc!r}"
        cv = bp.constant_value(mod_entities[orig])
        assert cv is not None and len(cv.cases) == 1, f"unfolded module parameter {orig!r}"
        assert isinstance(cv.cases[0].value, float), (orig, cv.cases[0].value)

    slassq_cpp = ctx._emitted[str(src / "slassq.f90")]["cpp"]
    for loc in expected_orig:
        assert re.search(rf"\b{loc}\b", slassq_cpp) is None, (
            f"local alias {loc!r} should be inlined in slassq.cpp"
        )


def test_model_inquiry_must_not_guess_when_the_type_is_unknown(tmp_path: Path) -> None:
    """When the argument's type is unknown (undeclared under IMPLICIT NONE), Path A refuses to guess."""
    assert "DIGITS" in _MODEL_INQUIRIES
    assert _MODEL_BY_TYPE["f2c_r4"]["DIGITS"] == 24
    assert _MODEL_BY_TYPE["f2c_i4"]["DIGITS"] == 31

    res, vals = _eval_single_file_params(
        tmp_path,
        "program p\n"
        "  implicit none\n"
        "  integer, parameter :: d = digits(x)\n"
        "end program p\n",
    )
    assert not res.ok
    assert "d" not in vals


@pytest.mark.parametrize("kind_num, type_name, expected", [
    (1, "f2c_i1", 2 ** 7 - 1),
    (2, "f2c_i2", 2 ** 15 - 1),
    (4, "f2c_i4", 2 ** 31 - 1),
    (8, "f2c_i8", 2 ** 63 - 1),
])
def test_huge_of_an_integer_argument_answers_its_own_model(tmp_path: Path, kind_num: int, type_name: str, expected: int) -> None:
    """``HUGE(0_kind)`` answers the argument's own integer width model."""
    assert _MODEL_BY_TYPE[type_name]["HUGE"] == expected
    res, vals = _eval_single_file_params(
        tmp_path,
        "program p\n"
        "  implicit none\n"
        f"  integer({kind_num}), parameter :: h = huge(0_{kind_num})\n"
        "  print *, h\n"
        "end program p\n",
    )
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert vals["h"] == expected


def test_huge_of_a_real_argument_keeps_the_real_model(tmp_path: Path) -> None:
    """``HUGE(1.0_4)`` uses the REAL model ``(1 - b**-p) * b**emax``."""
    expected = 3.4028234663852886e38
    assert _MODEL_BY_TYPE["f2c_r4"]["HUGE"] == expected
    res, vals = _eval_single_file_params(
        tmp_path,
        "program p\n"
        "  implicit none\n"
        "  real(4), parameter :: h = huge(1.0_4)\n"
        "  print *, h\n"
        "end program p\n",
    )
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert vals["h"] == expected


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
