"""Tests for non-NUL-terminated fortran_char passed to OPEN/CLOSE specifiers.

Provenance:
  - benchmark/017-toml-f/toml-f/test/version/fpm.f90 (toml-f/fpm)

Root cause:
  f2c::fortran_char allocates exact non-NUL-terminated heap storage and exposes
  an implicit operator const char*(). inquire_file() routes all
  is_f2c_char_scalar_v<S> types through fstring_view(data, len), but
  open_builder (file/status/access/form/blank/position/action/delim/sign/
  decimal/pad) and close_builder (status) only overloaded const char*,
  std::string, fstring<N>, and fstring_view. Passing a fortran_char therefore
  fell through to const char* and called strlen past the end of the buffer.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_open_and_close_with_fortran_char_under_asan(tmp_path: Path) -> None:
    target = tmp_path / "data.txt"
    # Pad filename to an exact 57-byte-like non-trivial path length.
    fname_str = str(target)
    src = tmp_path / "gap_open_close_fortran_char_non_nul.F90"
    src.write_text(
        "program main\n"
        "  implicit none\n"
        "  character(len=:), allocatable :: fname, st_open, st_close, line\n"
        "  integer :: u\n"
        f"  fname = '{fname_str}'\n"
        "  st_open = 'replace'\n"
        "  st_close = 'keep'\n"
        "  open(newunit=u, file=fname, status=st_open, action='write')\n"
        "  write(u, '(a)') 'hello-tomlf'\n"
        "  close(u, status=st_close)\n"
        "  allocate(character(len=32) :: line)\n"
        "  st_open = 'old'\n"
        "  st_close = 'delete'\n"
        "  open(newunit=u, file=fname, status=st_open, action='read')\n"
        "  read(u, '(a)') line\n"
        "  close(u, status=st_close)\n"
        "  if (trim(line) /= 'hello-tomlf') error stop 1\n"
        "end program main\n",
        encoding="utf-8",
    )

    parsed = parse_source_file(src)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]

    emitted = ctx._emitted[str(src)]
    (tmp_path / f"{src.stem}.h").write_text(emitted["h"], encoding="utf-8")
    cpp = tmp_path / f"{src.stem}.cpp"
    cpp.write_text(emitted["cpp"], encoding="utf-8")
    exe = tmp_path / "gap_open_close_fortran_char_non_nul"

    comp = subprocess.run(
        [
            "g++", "-std=c++17", "-fsanitize=address", "-fno-omit-frame-pointer",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp),
            "-o", str(exe),
        ],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, f"g++ failed:\n{comp.stderr}\n{emitted['cpp']}"

    run = subprocess.run(
        [str(exe)],
        capture_output=True,
        text=True,
        env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0"},
    )
    assert run.returncode == 0, (
        f"binary failed (rc={run.returncode}):\n{run.stderr}\n{emitted['cpp']}"
    )
    assert "ERROR: AddressSanitizer" not in run.stderr, run.stderr
