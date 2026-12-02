"""Unit tests for CALL statements targeting separate-file external FUNCTIONs under gfortran."""

from __future__ import annotations

import subprocess
from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_pipeline(paths: list[Path]) -> tuple[PassContext, object]:
    files = []
    for path in paths:
        preproc = _build_preproc_file_record(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(path.parent)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": files}, fail_fast=False)
    return ctx, res


def test_call_to_separate_file_external_function_succeeds_and_compiles(tmp_path: Path) -> None:
    fn_src = tmp_path / "khrfn1.f"
    fn_src.write_text(
        "      INTEGER FUNCTION KHRFN1(WORD1, I, WORD2, J)\n"
        "      INTEGER WORD1(1), I, WORD2, J\n"
        "      KHRFN1 = WORD1(I) + WORD2 + J\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )
    caller_src = tmp_path / "caller.f"
    caller_src.write_text(
        "      SUBROUTINE CALLER(UNIVC, AT)\n"
        "      INTEGER UNIVC(4), AT\n"
        "      CALL KHRFN1(UNIVC(1), 1, AT, 1)\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )
    ctx, res = _run_pipeline([fn_src, caller_src])
    assert res.ok, [f"{d.code}:{d.message}" for d in res.diagnostics.errors()]
    for src_p in (fn_src, caller_src):
        emitted = ctx._emitted[str(src_p)]
        if emitted.get("h"):
            (tmp_path / f"{src_p.stem}.h").write_text(emitted["h"], encoding="utf-8")
    caller_cpp = tmp_path / "caller.cpp"
    caller_cpp.write_text(ctx._emitted[str(caller_src)]["cpp"], encoding="utf-8")
    proc = subprocess.run(
        ["g++", "-fsyntax-only", "-std=c++17", f"-I{tmp_path}", f"-I{REPO_ROOT / 'src'}", str(caller_cpp)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_call_to_same_file_function_still_rejected_under_gfortran(tmp_path: Path) -> None:
    src = tmp_path / "same_file.f"
    src.write_text(
        "      INTEGER FUNCTION KHRFN1(X)\n"
        "      INTEGER X\n"
        "      KHRFN1 = X\n"
        "      RETURN\n"
        "      END\n"
        "      SUBROUTINE CALLER(X)\n"
        "      INTEGER X\n"
        "      CALL KHRFN1(X)\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )
    _ctx, res = _run_pipeline([src])
    assert not res.ok
    assert any("E_CONFLICT" in d.code for d in res.diagnostics.errors())
