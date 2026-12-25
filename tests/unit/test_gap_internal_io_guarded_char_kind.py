"""Test internal-file and format CHARACTER detection across guarded character kinds.

Provenance:
  - benchmark/016-json-fortran/json-fortran/src/json_string_utilities.F90
  - benchmark/016-json-fortran/json-fortran/test/jf_test_03.F90
  - benchmark/016-json-fortran/json-fortran/test/jf_test_04.F90

Root cause:
  _stmt_io.py calls expr_type_in_domain(program, node_id), which returns None
  whenever a CHARACTER expression has multiple guarded TypeExpr cases (e.g.
  kind=CK where CK is selected_char_kind('ISO_10646') under USE_UCS4 and
  selected_char_kind('DEFAULT') otherwise). Internal files and character
  formats then fall through to external-unit f2c::write/f2c::read calls.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_internal_file_and_format_with_guarded_char_kind(tmp_path: Path) -> None:
    src = tmp_path / "gap_internal_io_guarded_char_kind.F90"
    src.write_text(
        "module m_guarded_io\n"
        "  implicit none\n"
        "#ifdef USE_UCS4\n"
        "  integer, parameter :: CK = selected_char_kind('ISO_10646')\n"
        "#else\n"
        "  integer, parameter :: CK = selected_char_kind('DEFAULT')\n"
        "#endif\n"
        "contains\n"
        "  subroutine fmt_and_parse(ival, fmt_s, str, out_i)\n"
        "    integer, intent(in) :: ival\n"
        "    character(kind=CK, len=*), intent(in) :: fmt_s\n"
        "    character(kind=CK, len=*), intent(out) :: str\n"
        "    integer, intent(out) :: out_i\n"
        "    character(kind=CK, len=10) :: buf\n"
        "    write(buf, '(I10)') ival\n"
        "    write(str, fmt_s) ival\n"
        "    read(str, '(I10)') out_i\n"
        "  end subroutine fmt_and_parse\n"
        "end module m_guarded_io\n"
        "program main\n"
        "  use m_guarded_io\n"
        "  implicit none\n"
        "  character(kind=CK, len=20) :: s\n"
        "  integer :: out_i\n"
        "  call fmt_and_parse(42, '(I10)', s, out_i)\n"
        "  if (out_i /= 42) error stop 1\n"
        "  write(s, *) 7\n"
        "  read(s, *) out_i\n"
        "  if (out_i /= 7) error stop 2\n"
        "  print *, 'OK', out_i\n"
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
    cpp_text = emitted["cpp"]
    assert "f2c::write(str," not in cpp_text, cpp_text
    assert "f2c::write(buf," not in cpp_text, cpp_text
    assert "f2c::read(str," not in cpp_text, cpp_text

    exe = tmp_path / f"{src.stem}.exe"
    check = subprocess.run(
        [
            "g++", "-std=c++17",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp),
            "-o", str(exe),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, f"g++ failed:\n{check.stderr}"
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "OK" in run.stdout
