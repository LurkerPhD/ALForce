"""Regression: the callee's ``#include`` path must be where the header is
actually written — one rule, both sides (see :mod:`src.output_layout`).
"""

from __future__ import annotations

from pathlib import Path

from src.output_layout import assign_dirs
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _run_multi(files: list[tuple[Path, str]]) -> tuple[PassContext, object]:
    parsed_files = []
    for path, body in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        pre = _build_preproc_file_record(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(path.parent)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    return ctx, res


class TestCrossFileHeaderPathDepth:
    def test_nested_callee_header_path_is_the_callees_own_relative_path(self, tmp_path: Path) -> None:
        """``EMG/EMG1/callee.f90`` is included as ``EMG/EMG1/callee.h`` in ``caller.cpp``."""
        root = tmp_path / "proj" / "Source"
        caller = root / "EMG" / "EMG1" / "caller.f90"
        callee = root / "EMG" / "EMG1" / "callee.f90"
        other = root / "UTIL" / "other.f90"

        ctx, _res = _run_multi([
            (
                caller,
                "subroutine caller()\n  call get_elem_agrid_bgrid()\nend subroutine caller\n",
            ),
            (
                callee,
                "subroutine get_elem_agrid_bgrid()\nend subroutine get_elem_agrid_bgrid\n",
            ),
            (
                other,
                "subroutine other()\nend subroutine other\n",
            ),
        ])

        caller_tu = next(tu for tu in ctx._cpp_units if Path(tu.source_path).resolve() == caller.resolve())
        assert "EMG/EMG1/callee.h" in caller_tu.cpp_includes, caller_tu.cpp_includes
        caller_cpp = ctx._emitted[str(caller)]["cpp"]
        assert '#include "EMG/EMG1/callee.h"' in caller_cpp
        assert assign_dirs([caller, callee, other], [root])[callee.resolve()] == "EMG/EMG1"

    def test_a_single_level_callee_keeps_matching_layout(self, tmp_path: Path) -> None:
        """A single-level tree under an explicit root spells ``mis/na12if.h`` and flat commonpath spells ``na12if.h``."""
        root = tmp_path / "proj" / "source"
        caller = root / "mis" / "caller.f"
        callee = root / "mis" / "na12if.f"

        ctx, _res = _run_multi([
            (
                caller,
                "      subroutine caller()\n      call na12if()\n      end\n",
            ),
            (
                callee,
                "      subroutine na12if()\n      end\n",
            ),
        ])

        caller_tu = next(tu for tu in ctx._cpp_units if Path(tu.source_path).resolve() == caller.resolve())
        assert "na12if.h" in caller_tu.cpp_includes
        assert assign_dirs([caller, callee], [root])[callee.resolve()] == "mis"
