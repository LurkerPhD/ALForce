"""NetCDF-Fortran nf_test/test_put.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_put.F
    (every procedure includes ``tests.inc``; e.g. lines 3814-3824 in
    ``test_nf_put_vars_text`` declare arrays with repeated ``MAX_RANK`` /
    ``MAX_NELS`` macros and trailing column filler past column 72, while
    the ``#ifdef NF_INT1_T`` / ``#ifdef NF_INT2_T`` procedures include the
    same header again)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (``#ifndef UD_TESTS_INC`` include guard defines ``MAX_RANK`` / etc.
    and uses guarded macros in declarations outside the guard)

Observed failure:
  A fixed-form source includes a header whose macro definitions sit inside
  an include guard.  One physical declaration line uses the same guarded
  macro three times and its trailing content extends past fixed-form
  column 72 (so normalization splits the line at the column-72 boundary).
  ``item_to_root`` in ``src/alforce/hir/source_program_builder.py`` raises
  ``guarded syntax choice has no unique exact token-DAG arm match`` for
  continuation ``MAX_RANK``: the normalized token DAG holds duplicate
  top-level ``SourceChoice`` nodes with the same continuation key instead
  of one, so the single syntax choice has two candidate owners.
  Keeping the line within column 72 parses cleanly.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef G
#define G
#define MAX_RANK 3
#endif
"""

_SOURCE = (
    "        subroutine a()\n"
    "#include \"tests.inc\"\n"
    "        integer a(MAX_RANK), b(MAX_RANK), c(MAX_RANK), " + "x" * 28 + "\n"
    "        end\n"
)


def test_guarded_macro_col72_repeat_arm_match(tmp_path):
    (tmp_path / "tests.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_col72_repeat_arm_duplicate.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
