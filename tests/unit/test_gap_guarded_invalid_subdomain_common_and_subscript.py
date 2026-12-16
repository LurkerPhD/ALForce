"""Tests for skipping dead SOURCE_INVALID subdomains in COMMON layout and subscripts.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F + tests.inc
    (header guard ``#ifndef UD_TESTS_INC / #define UD_TESTS_INC ... #endif``
    creates a dead ``defined(UD_TESTS_INC)`` subdomain where macro array
    dimensions remain unexpanded, causing the enclosing entity to be dropped
    while ``COMMON /.../`` and scalar subscript checks still analyzed that
    dead branch).

Once a subdomain guard is proven contained in a scope's ``SOURCE_INVALID``
domain, ``StorageLifecyclePlanPass`` must skip ``COMMON``/``EQUIVALENCE``
records restricted to that dead domain, and expression solving must skip
scalar-subscript diagnostics confined to that dead domain.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def test_source_invalid_include_guard_branch_skips_common_and_subscript_errors(
    tmp_path: Path,
) -> None:
    (tmp_path / "inc_guard.inc").write_text(
        "#ifndef MY_INC_GUARD\n"
        "#define MY_INC_GUARD\n"
        "#define NDIMS 4\n"
        "#endif\n"
        "      LOGICAL FLAG_A\n"
        "      INTEGER DIM_LEN(NDIMS)\n"
        "      COMMON /MYCOM/ FLAG_A, DIM_LEN\n"
        "      DOUBLEPRECISION MY_HASH\n"
        "      DOUBLEPRECISION MY_HASH4\n",
        encoding="utf-8",
    )
    src = tmp_path / "tu_inc_guard.F"
    src.write_text(
        "      SUBROUTINE INIT_DIMS()\n"
        "      IMPLICIT NONE\n"
        '#include "inc_guard.inc"\n'
        "      DIM_LEN(1) = 2\n"
        "      FLAG_A = .TRUE.\n"
        "      END\n"
        "#ifdef USE_EXTREME\n"
        "      FUNCTION MY_HASH(X)\n"
        "      IMPLICIT NONE\n"
        "      INTEGER X\n"
        '#include "inc_guard.inc"\n'
        "      MY_HASH = DBLE(X)\n"
        "      END\n"
        "#else\n"
        "      FUNCTION MY_HASH(X)\n"
        "      IMPLICIT NONE\n"
        "      INTEGER X\n"
        '#include "inc_guard.inc"\n'
        "      MY_HASH = DBLE(X) + 1.0D0\n"
        "      END\n"
        "#endif\n"
        "      FUNCTION MY_HASH4(X)\n"
        "      IMPLICIT NONE\n"
        "      INTEGER X\n"
        '#include "inc_guard.inc"\n'
        "      MY_HASH4 = MY_HASH(X)\n"
        "      END\n",
        encoding="utf-8",
    )
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, list(res.diagnostics.errors())
    assert getattr(ctx, "_cpp_units", None), "expected lowered C++ translation units"


def test_unconditional_scalar_subscript_still_reports_e_type(tmp_path: Path) -> None:
    src = tmp_path / "scalar_sub.F"
    src.write_text(
        "      SUBROUTINE BAD_SUB()\n"
        "      IMPLICIT NONE\n"
        "      INTEGER X\n"
        "      X(1) = 2\n"
        "      END\n",
        encoding="utf-8",
    )
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert not res.ok
    assert any(
        err.code == "E_TYPE" and "cannot apply array subscript to scalar variable" in err.message
        for err in res.diagnostics.errors()
    )
