"""External module derived types must not be redefined when multiple consumer headers are included.

Provenance:
  - ``build_tblite/f2c_log/baseline.log`` (BUILD_FAIL) compiling
    ``build/_deps/toml-f-src/test/unit/main.cpp``:
    ``main.cpp`` includes ``build.h``, ``lexer.h``, ``parser.h``, ``ser.h``,
    ``sort.h``, ``utils.h``, and ``main.h``, all of which ``USE testdrive``
    (an external, unconverted module from ``test-drive``).
  - First errors:
    ``lexer.h:199:8: error: redefinition of 'struct color_code'``
    ``lexer.h:205:8: error: redefinition of 'struct color_output'``
    ``lexer.h:232:8: error: redefinition of 'struct error_type_testdrive'``
    ``lexer.h:261:8: error: redefinition of 'struct junit_output'``
    ``lexer.h:370:8: error: redefinition of 'struct testsuite_type_testdrive'``
    ``lexer.h:399:8: error: redefinition of 'struct unittest_type_testdrive'``
    ``lexer.h:438:35: error: redefinition of 'struct f2c::poly_native_vtab<color_code>'``
    ``lexer.h:439:35: error: redefinition of 'struct f2c::poly_gfortran_type_name<color_code>'``
    (repeated identically across ``parser.h``, ``ser.h``, ``sort.h``,
    ``utils.h``, and ``main.h`` — 6 headers × 18 redefinition errors).

Root cause (not regression — pre-existing gap since commit d68d0f44b):
  - ``src/alforce/lowering/bound_unit.py`` (lines 1981-1999) prepends all
    ``ext_structs[ext_fid]`` from ``external_file_set`` into ``tu.struct_defs``
    for every consumer TU header. Unlike ``global_vars`` (which received
    ``is_ext_module_stub=True`` and per-symbol guards in commit a6c093b67),
    external module struct definitions carry no stub marker or per-type guard.
  - ``src/alforce/cpp_ir/_emit_header.py`` (``_emit_struct_defs`` and
    ``_emit_poly_parents``) emits ``struct <name> { ... };`` and the
    ``f2c::poly_*`` specializations unconditionally into each consumer header,
    so including two or more consumer headers in one ``.cpp`` fails to compile.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]

_EXT_MOD_SRC = """\
module ext_types
  implicit none
  type :: color_code
    integer :: code = 0
  end type color_code
end module ext_types
"""

_SUITE_A_SRC = """\
module suite_a
  use ext_types, only : color_code
  implicit none
contains
  subroutine run_a(c)
    type(color_code), intent(inout) :: c
    c%code = c%code + 1
  end subroutine run_a
end module suite_a
"""

_SUITE_B_SRC = """\
module suite_b
  use ext_types, only : color_code
  implicit none
contains
  subroutine run_b(c)
    type(color_code), intent(inout) :: c
    c%code = c%code + 2
  end subroutine run_b
end module suite_b
"""

_MAIN_SRC = """\
program main_prog
  use ext_types, only : color_code
  use suite_a, only : run_a
  use suite_b, only : run_b
  implicit none
  type(color_code) :: c
  call run_a(c)
  call run_b(c)
  print *, c%code
end program main_prog
"""


def test_ext_module_derived_type_not_redefined_across_headers(tmp_path: Path) -> None:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required to generate prebuilt .mod fixtures")

    inc_dir = tmp_path / "inc"
    inc_dir.mkdir(parents=True, exist_ok=True)
    ext_src = tmp_path / "ext_types.f90"
    ext_src.write_text(_EXT_MOD_SRC, encoding="utf-8")
    ext_obj = tmp_path / "ext_types.o"
    subprocess.run(
        [gfortran, "-c", f"-J{inc_dir}", str(ext_src), "-o", str(ext_obj)],
        check=True,
    )

    suite_a = tmp_path / "suite_a.f90"
    suite_b = tmp_path / "suite_b.f90"
    main_prog = tmp_path / "main_prog.f90"
    suite_a.write_text(_SUITE_A_SRC, encoding="utf-8")
    suite_b.write_text(_SUITE_B_SRC, encoding="utf-8")
    main_prog.write_text(_MAIN_SRC, encoding="utf-8")

    # Verify Fortran reference builds and runs cleanly.
    ref_exe = tmp_path / "ref_exe"
    ref_build = subprocess.run(
        [
            gfortran, f"-J{inc_dir}",
            str(ext_obj), str(suite_a), str(suite_b), str(main_prog),
            "-o", str(ref_exe),
        ],
        capture_output=True,
        text=True,
    )
    assert ref_build.returncode == 0, ref_build.stderr
    ref_run = subprocess.run([str(ref_exe)], capture_output=True, text=True)
    assert ref_run.returncode == 0, ref_run.stderr
    assert ref_run.stderr == ""
    assert ref_run.stdout.strip() == "3"

    # Remove external source so alforce treats ext_types as an external prebuilt .mod.
    ext_src.unlink()

    parsed_files = [
        parse_source_file(path, include_dirs=[str(inc_dir)])
        for path in (suite_a, suite_b, main_prog)
    ]
    for parsed in parsed_files:
        assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    ctx.mod_dirs = (str(inc_dir),)
    result = create_full_pipeline().run(
        ctx, {"step": "parse", "files": parsed_files}, fail_fast=False,
    )
    assert result.ok, [d.message for d in result.diagnostics.errors()]

    for src_path, emitted in ctx._emitted.items():
        stem = Path(src_path).stem
        if "h" in emitted:
            (tmp_path / f"{stem}.h").write_text(emitted["h"], encoding="utf-8")
        if "cpp" in emitted:
            (tmp_path / f"{stem}.cpp").write_text(emitted["cpp"], encoding="utf-8")

    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(tmp_path / "main_prog.cpp"),
            "-o", str(tmp_path / "main_prog.o"),
        ],
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stderr
