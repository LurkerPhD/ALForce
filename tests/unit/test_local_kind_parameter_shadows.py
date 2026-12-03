"""Same-named PROGRAM units in separate files must keep their own local KIND parameters."""

from __future__ import annotations

from pathlib import Path
import pytest

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker

_SIBLING_TEMPLATE = """\
      PROGRAM DMD_TEST
      use iso_fortran_env, only: {kind}
      IMPLICIT NONE
      integer, parameter :: WP = {kind}
      REAL(KIND=WP), ALLOCATABLE, DIMENSION(:) :: DA
      ALLOCATE(DA(2))
      DA(1) = 1.0_WP
      WRITE(6,*) DA(1)
      END
"""


def _body(text: str) -> str:
    return "\n".join(
        ln for ln in text.splitlines() if not ln.lstrip().startswith("//")
    )


def test_same_named_units_keep_their_own_kind(tmp_path: Path) -> None:
    """Four coexisting ``PROGRAM DMD_TEST`` files each resolve their own WP."""
    want = {"d": "real64", "z": "real64", "s": "real32", "c": "real32"}
    parsed_files = []
    paths: dict[str, Path] = {}
    for tag, k in want.items():
        p = tmp_path / f"{tag}chkdmd.f90"
        p.write_text(_SIBLING_TEMPLATE.format(kind=k), encoding="utf-8")
        pre = _build_preproc_file_record(
            {"id": p.stem, "path": str(p), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)
        paths[tag] = p

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]

    for tag, k in want.items():
        body = _body(ctx._emitted[str(paths[tag])]["cpp"])
        expect = "f2c_r8" if k == "real64" else "f2c_r4"
        other = "f2c_r4" if expect == "f2c_r8" else "f2c_r8"
        assert expect in body, f"{tag}chkdmd WP={k} expected {expect}:\n{body}"
        assert other not in body, f"{tag}chkdmd leaked sibling width {other}:\n{body}"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
