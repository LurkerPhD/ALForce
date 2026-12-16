"""Tests for filtering invalid call variants before lowering argument slots.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F + tests.inc
    called by another translation unit.

When a ``CallPlan`` has multiple ``variant.cases`` covering both valid and
``SOURCE_INVALID`` subdomains, argument slots only hold live cases on the
valid domain. Call lowering must narrow ``CallPlan.guard`` out of proven
``SOURCE_INVALID``/``INPUT_MISSING`` subdomains before iterating variants so
``_call_parts`` never receives a dead invalid variant with empty argument
cases.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def test_multi_variant_function_call_skips_source_invalid_variant_in_lowering(
    tmp_path: Path,
) -> None:
    (tmp_path / "inc_guard.inc").write_text(
        "#ifndef MY_INC_GUARD\n"
        "#define MY_INC_GUARD\n"
        "#define NDIMS 4\n"
        "#define MAX_RANK 3\n"
        "#endif\n"
        "      CHARACTER*(2+MAX_RANK) VAR_NAME(NDIMS)\n"
        "      INTEGER DIM_LEN(NDIMS)\n"
        "      COMMON /MYCOM/ VAR_NAME\n"
        "      COMMON /MYCOM2/ DIM_LEN\n"
        "      INTEGER ROLL\n",
        encoding="utf-8",
    )
    f1 = tmp_path / "u.F"
    f1.write_text(
        "      FUNCTION ROLL(S)\n"
        "      IMPLICIT NONE\n"
        "      CHARACTER*(*) S\n"
        '#include "inc_guard.inc"\n'
        "      ROLL = LEN(S)\n"
        "      END\n"
        "      SUBROUTINE DO_WORK(S)\n"
        "      IMPLICIT NONE\n"
        "      CHARACTER*(*) S\n"
        '#include "inc_guard.inc"\n'
        "      END\n"
        "#ifdef USE_EXTREME\n"
        "      SUBROUTINE OPT_SUB()\n"
        "      IMPLICIT NONE\n"
        '#include "inc_guard.inc"\n'
        "      END\n"
        "#else\n"
        "      SUBROUTINE OPT_SUB()\n"
        "      IMPLICIT NONE\n"
        '#include "inc_guard.inc"\n'
        "      END\n"
        "#endif\n",
        encoding="utf-8",
    )
    f2 = tmp_path / "t.F"
    f2.write_text(
        "      SUBROUTINE TEST_CALL(I, OUTV)\n"
        "      IMPLICIT NONE\n"
        "      INTEGER I, OUTV\n"
        '#include "inc_guard.inc"\n'
        "      OUTV = ROLL(VAR_NAME(I))\n"
        "      CALL DO_WORK(VAR_NAME(I))\n"
        "      END\n",
        encoding="utf-8",
    )
    p1 = parse_source_file(f1, include_dirs=[str(tmp_path)])
    p2 = parse_source_file(f2, include_dirs=[str(tmp_path)])
    assert p1["status"] == "ok", p1.get("errors")
    assert p2["status"] == "ok", p2.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [p1, p2]}, fail_fast=False)
    assert res.ok, list(res.diagnostics.errors())
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None and len(cpp_units) == 2
