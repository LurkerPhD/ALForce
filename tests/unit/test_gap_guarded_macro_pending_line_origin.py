"""NetCDF-Fortran nf_test/test_get.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (guarded ``#ifdef NF_INT1_T`` procedures after ``#include "tests.inc"``
    that reference ``MAX_RANK``/``MAX_NELS`` inside their statements)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (``#ifndef UD_TESTS_INC`` guard, ``#define NDIMS 5`` / ``MAX_RANK`` /
    ``MAX_NELS``, then ``INTEGER ... DIM_LEN(NDIMS)`` followed by trailing
    lines that push the fixed-form normalizer's pending-line buffer to its
    8-line flush threshold)

Root cause:
  The fixed-form normalizer holds a bounded pending-line buffer and only
  flushes it when the buffer reaches 8 physical lines and a non-comment line
  follows.  When an included header's declaration (which already emits a
  guarded macro-expansion choice for ``NDIMS`` defined inside the include
  guard) is followed by enough trailing lines to cross that threshold, the
  flush re-maps the character sources of the following logical lines onto
  the wrong origin.  The body's ``MAX_NELS`` macro-expansion choice then
  carries the same continuation key as the header's ``NDIMS`` choice, so
  ``item_to_root`` in ``src/alforce/hir/source_program_builder.py`` sees two
  token-DAG candidates for one key and raises
  ``guarded syntax choice has no unique exact token-DAG arm match``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = (
    "#ifndef UD_TESTS_INC\n"
    "#define NDIMS 5\n"
    "#define MAX_NELS 64\n"
    "#endif\n"
    "      INTEGER DIM_LEN(NDIMS)\n"
    + "\n" * 7
)

_SOURCE = """\
#include "tests.inc"
            if (x .lt. MAX_NELS) stop 2
"""


def test_guarded_macro_after_pending_line_flush_parses(tmp_path):
    (tmp_path / "tests.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_pending_line_origin.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
