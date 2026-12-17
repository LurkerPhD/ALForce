"""NetCDF-Fortran nf_test/test_put.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_put.F
    (fixed-format line 2751 ``if (var_dimid(j,i) .ne. RECDIM) then``
    padded with trailing spaces past column 72, plus the trailing
    ``#ifdef NF_INT1_T`` / ``#ifdef NF_INT2_T`` procedures that include
    ``tests.inc`` and reference ``BAD_VARID``)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (``#ifndef UD_TESTS_INC`` guard defining ``NVARS`` / ``RECDIM`` /
    ``BAD_VARID``, followed outside the guard by a declaration expanding
    ``NVARS``)

Observed failure:
  A fixed-format source line whose trailing padding extends past column 72
  ends with ``then`` and uses a guarded macro (``RECDIM``) inside an ``if``
  condition, while a later ``#ifdef`` block references another guarded macro
  (``BAD_VARID``).  The include-guard cross-product produces guarded
  syntax arms that cannot be matched to a unique token-DAG source choice,
  so ``item_to_root`` in ``src/alforce/hir/source_program_builder.py``
  raises ``guarded syntax choice has no unique exact token-DAG arm match``.
  Removing only the trailing padding past column 72 parses cleanly.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NVARS 136
#define RECDIM 1
#define BAD_VARID -2
#endif
      INTEGER VAR_DIMID(3,NVARS)
"""

_PAD = " " * 24  # pushes the IF line past fixed-form column 72

_SOURCE = (
    "        subroutine s()\n"
    "#include \"tests.inc\"\n"
    f"                if (var_dimid(j,i) .ne. RECDIM) then{_PAD}\n"
    "        end\n"
    "#ifdef NF_INT1_T\n"
    "        err = f(BAD_VARID)\n"
    "#endif\n"
    "        end\n"
)


def test_guarded_macro_fixed_form_col72_parses(tmp_path):
    (tmp_path / "tests.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_fixed_form_col72_arm_match.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
