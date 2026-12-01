"""Bit-op width placeholder resolution in ``intrinsics.runtime_name`` and Path A lowering.

The runtime paths at both widths are exercised by
``tests/runtime/runtime_width_paths_compile.cpp``; here we test the Python
table substitution (``{w}`` resolved once from width) and Path A PARAMETER /
runtime ``NOT`` and ``ISHFT`` emission at ``int_width=4`` and ``int_width=8``.
"""

from __future__ import annotations

from pathlib import Path

from src.intrinsics import runtime_name
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def test_runtime_name_resolves_width_placeholder_once():
    assert runtime_name("NOT", int_width=4) == "f2c::bit_not<f2c_i4>"
    assert runtime_name("NOT", int_width=8) == "f2c::bit_not<f2c_i8>"
    assert runtime_name("ISHFT", int_width=8) == "f2c::ishft"
    assert "{w}" not in runtime_name("NOT", int_width=4)
    assert "{w}" not in runtime_name("NOT", int_width=8)


def test_path_a_not_and_ishft_emit_clean_widths_without_placeholders(tmp_path: Path):
    src = tmp_path / "bit_widths.f90"
    src.write_text(
        "program bit_widths\n"
        "  implicit none\n"
        "  integer, parameter :: pnot = not(0)\n"
        "  integer, parameter :: psh = ishft(ishft(0, 1), -1)\n"
        "  integer :: x, y\n"
        "  x = 0\n"
        "  y = not(x) + ishft(ishft(x, 1), -1) + pnot + psh\n"
        "  y = ishft(shift=x, i=1) + ishft(1_4, x) + y\n"
        "  print *, y\n"
        "end program bit_widths\n",
        encoding="utf-8",
    )
    for width in (4, 8):
        preproc = _build_preproc_file_record(
            {"id": src.stem, "path": str(src), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config({
            "int_width": width,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        })
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        cpp = ctx._emitted[str(src)]["cpp"]
        assert "{w}" not in cpp
        assert f"f2c::bit_not<f2c_i{width}>" in cpp
        assert f"f2c::ishft(static_cast<f2c_i{width}>(1), x)" in cpp
        assert "f2c::ishft(static_cast<f2c_i4>(f2c_i4(1)), x)" in cpp
        assert f"f2c::bit_not<f2c_i{width}><f2c_i{width}>" not in cpp
