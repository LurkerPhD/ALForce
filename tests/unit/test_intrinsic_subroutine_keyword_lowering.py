"""Unit tests for keyword and deferred-character intrinsic subroutine lowering."""

from __future__ import annotations

import subprocess
from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_keyword_intrinsic_subroutines_lower_and_compile(tmp_path: Path) -> None:
    src = tmp_path / "intr_kw.f90"
    src.write_text(
        "module intr_kw\n"
        "  implicit none\n"
        "contains\n"
        "  subroutine query(idx, var, arg, val, cmax)\n"
        "    integer, intent(in) :: idx\n"
        "    character(len=*), intent(in) :: var\n"
        "    character(len=:), allocatable, intent(out) :: arg, val\n"
        "    integer, intent(out), optional :: cmax\n"
        "    character(len=8) :: d\n"
        "    character(len=10) :: t\n"
        "    integer :: length, stat\n"
        "    call date_and_time(date=d, time=t)\n"
        "    call get_command_argument(idx, length=length, status=stat)\n"
        "    if (length > 0) then\n"
        "      allocate(character(len=length) :: arg)\n"
        "      call get_command_argument(idx, arg, status=stat)\n"
        "    end if\n"
        "    call get_environment_variable(var, length=length, status=stat)\n"
        "    if (length > 0) then\n"
        "      allocate(character(len=length) :: val)\n"
        "      call get_environment_variable(var, val, status=stat)\n"
        "    end if\n"
        "    call system_clock(count_max=cmax)\n"
        "  end subroutine query\n"
        "end module intr_kw\n",
        encoding="utf-8",
    )
    pre = _build_preproc_file_record(
        {"id": "intr_kw", "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [f"{d.code}:{d.message}" for d in res.diagnostics.errors()]
    emitted = ctx._emitted[str(src)]
    if emitted.get("h"):
        (tmp_path / "intr_kw.h").write_text(emitted["h"], encoding="utf-8")
    cpp_path = tmp_path / "intr_kw.cpp"
    cpp_path.write_text(emitted["cpp"], encoding="utf-8")
    assert "f2c::date_and_time(" in emitted["cpp"]
    assert "f2c::get_command_argument(" in emitted["cpp"]
    assert "f2c::get_environment_variable(" in emitted["cpp"]
    assert "f2c::make_char_out_slot(" in emitted["cpp"]
    assert "f2c::absent_char_out()" in emitted["cpp"]
    proc = subprocess.run(
        [
            "g++",
            "-fsyntax-only",
            "-std=c++17",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src'}",
            str(cpp_path),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
