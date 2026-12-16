"""Tests for coalescing mutually exclusive guarded function definitions during lowering.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F
    (``#ifdef USE_EXTREME_NUMBERS`` / ``#else`` each defining
    ``function hash(type, rank, index)``).

When a translation unit defines the same symbol under pairwise disjoint
preprocessor guards (e.g. ``#ifdef USE_EXTREME`` and ``#else``), C++ lowering
must coalesce those alternatives into a single ``CppFunction`` with
``guard_arms`` instead of emitting duplicate top-level ``extern "C"``
definitions that trip ``V005: Duplicate function name``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.cpp_ir.emitter import CppEmitter
from alforce.cpp_ir.nodes import CppExternBlock, CppFunction, CppTranslationUnit
from alforce.cpp_ir.validation import validate_translation_unit
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def test_mutually_exclusive_guarded_functions_coalesce_into_single_cpp_function(
    tmp_path: Path,
) -> None:
    src = tmp_path / "dup_hash.F"
    src.write_text(
        "#ifdef USE_EXTREME\n"
        "      DOUBLEPRECISION FUNCTION MY_HASH(X)\n"
        "      IMPLICIT NONE\n"
        "      INTEGER X\n"
        "      MY_HASH = DBLE(X)\n"
        "      END\n"
        "#else\n"
        "      DOUBLEPRECISION FUNCTION MY_HASH(X)\n"
        "      IMPLICIT NONE\n"
        "      INTEGER X\n"
        "      MY_HASH = DBLE(X) + 1.0D0\n"
        "      END\n"
        "#endif\n",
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
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None and len(cpp_units) == 1
    tu = cpp_units[0]
    funcs = tu.extern_c_blocks[0].functions
    matching = [fn for fn in funcs if fn.name.rstrip("_") == "my_hash"]
    assert len(matching) == 1
    assert matching[0].guard_arms
    emitted_cpp = CppEmitter().emit_translation_unit(tu)
    emitted_hdr = CppEmitter().emit_header(tu)
    assert "#ifdef USE_EXTREME" in emitted_cpp
    assert "#else" in emitted_cpp
    assert "#ifdef USE_EXTREME" in emitted_hdr


def test_overlapping_duplicate_functions_still_fail_validation() -> None:
    tu = CppTranslationUnit(
        source_path="/tmp/overlap.f",
        extern_c_blocks=[
            CppExternBlock(
                functions=[
                    CppFunction(name="dup_"),
                    CppFunction(name="dup_"),
                ]
            )
        ],
    )
    diags = validate_translation_unit(tu)
    assert any(d.code == "V005" and "dup_" in d.message for d in diags)
