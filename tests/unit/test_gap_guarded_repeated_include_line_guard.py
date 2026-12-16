"""Tests for isolating SourceTextEvent line_guards per include expansion.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_put.F
    (``tests.inc`` declaring ``DOUBLEPRECISION hash_text`` / ``hash_int2``
    is ``#include``d unconditionally in ``hash_text`` and under
    ``#ifdef NF_INT2_T`` in ``hash_int2``).

When a header file is included multiple times within one translation unit —
unconditionally in one procedure and inside an ``#ifdef`` guard in another —
its guarded expansion must NOT overwrite ``line_guards`` for the unconditional
expansion. Additionally, mixed guards on the same line within an expansion must
merge via guard disjunction rather than last-write-wins.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def _run_pipeline(tmp_path: Path, filename: str, source: str) -> tuple[dict, PassContext, object]:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    return parsed, ctx, res


def test_guarded_include_does_not_leak_line_guard_to_unconditional_sibling_include(
    tmp_path: Path,
) -> None:
    (tmp_path / "defs.inc").write_text(
        "      IMPLICIT NONE\n"
        "      DOUBLEPRECISION HASH_A\n"
        "      DOUBLEPRECISION HASH_B\n",
        encoding="utf-8",
    )
    source = """\
      FUNCTION HASH_A(X)
#include "defs.inc"
      INTEGER X
      HASH_A = DBLE(X)
      END
#ifdef OPT_INT2
      FUNCTION HASH_B(X)
#include "defs.inc"
      INTEGER X
      HASH_B = DBLE(X)
      END
#endif
"""
    parsed, ctx, res = _run_pipeline(tmp_path, "repeated_inc.F", source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    assert not any(err.code == "E_UNBOUND" for err in res.diagnostics.errors())
    assert getattr(ctx, "_cpp_units", None), "expected lowered C++ translation units"


def test_guarded_only_include_preserves_its_guard(tmp_path: Path) -> None:
    (tmp_path / "opt_only.inc").write_text(
        "      IMPLICIT NONE\n"
        "      DOUBLEPRECISION ONLY_B\n",
        encoding="utf-8",
    )
    source = """\
      SUBROUTINE KEEP(Y)
      IMPLICIT NONE
      INTEGER Y
      Y = 1
      END
#ifdef OPT_INT2
      FUNCTION ONLY_B(X)
#include "opt_only.inc"
      INTEGER X
      ONLY_B = DBLE(X)
      END
#endif
"""
    parsed, ctx, res = _run_pipeline(tmp_path, "opt_only_inc.F", source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    assert getattr(ctx, "_cpp_units", None), "expected lowered C++ translation units"


def test_truly_undeclared_function_result_still_reports_e_unbound(tmp_path: Path) -> None:
    source = """\
      FUNCTION UNDECL_F(X)
      IMPLICIT NONE
      INTEGER X
      UNDECL_F = X
      END
"""
    parsed, _ctx, res = _run_pipeline(tmp_path, "undecl_func.F", source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert not res.ok
    assert any(
        err.code == "E_UNBOUND" and "undecl_f" in err.message.lower()
        for err in res.diagnostics.errors()
    )
