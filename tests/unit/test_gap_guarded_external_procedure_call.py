"""Tests for resolving all guarded external procedure variants in calls and plans.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F
    (``function hash`` defined under ``#ifdef USE_EXTREME_NUMBERS`` and
    ``#else``, called unconditionally by ``function hash4``).

When an external procedure is defined under multiple mutually exclusive
preprocessor branches covering the call site's guard domain, HIR call
resolution and operation planning must collect all compatible external
procedure candidates rather than taking only the first one.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def _run_files(files: list[tuple[Path, str]]) -> tuple[PassContext, object]:
    parsed_list = []
    include_dir = str(files[0][0].parent)
    for path, src in files:
        path.write_text(src, encoding="utf-8")
        parsed = parse_source_file(path, include_dirs=[include_dir])
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_list.append(parsed)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_list}, fail_fast=False)
    return ctx, res


def test_unconditional_call_to_disjoint_guarded_external_function(tmp_path: Path) -> None:
    same_file_src = """\
#ifdef USE_EXTREME
      DOUBLEPRECISION FUNCTION MY_HASH(X)
      IMPLICIT NONE
      INTEGER X
      MY_HASH = DBLE(X)
      END
#else
      DOUBLEPRECISION FUNCTION MY_HASH(X)
      IMPLICIT NONE
      INTEGER X
      MY_HASH = DBLE(X) + 1.0D0
      END
#endif
      DOUBLEPRECISION FUNCTION MY_HASH4(X)
      IMPLICIT NONE
      INTEGER X
      DOUBLEPRECISION MY_HASH
      EXTERNAL MY_HASH
      MY_HASH4 = MY_HASH(X)
      END
"""
    other_caller_src = """\
      DOUBLEPRECISION FUNCTION CALLER_FN(X)
      IMPLICIT NONE
      INTEGER X
      DOUBLEPRECISION MY_HASH
      EXTERNAL MY_HASH
      CALLER_FN = MY_HASH(X)
      END
"""
    ctx, res = _run_files([
        (tmp_path / "guarded_ext_call.F", same_file_src),
        (tmp_path / "other_caller.F", other_caller_src),
    ])
    assert res.ok, list(res.diagnostics.errors())
    assert getattr(ctx, "_cpp_units", None), "expected lowered C++ translation units"


def test_unconditional_call_to_single_sided_guarded_function_still_errors(
    tmp_path: Path,
) -> None:
    src = """\
#ifdef USE_EXTREME
      DOUBLEPRECISION FUNCTION ONLY_OPT(X)
      IMPLICIT NONE
      INTEGER X
      ONLY_OPT = DBLE(X)
      END
#endif
      SUBROUTINE CALLER_SUB(Y)
      IMPLICIT NONE
      DOUBLEPRECISION Y
      Y = ONLY_OPT(1)
      END
"""
    _ctx, res = _run_files([(tmp_path / "single_sided.F", src)])
    assert not res.ok
    assert any(err.code == "E_UNBOUND" for err in res.diagnostics.errors())
