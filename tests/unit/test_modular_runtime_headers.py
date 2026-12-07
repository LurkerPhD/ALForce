"""Unit tests for modular runtime header opt-out emission (F2C_NO_*)."""

import sys
from pathlib import Path

from alforce.pipeline import cli_main


def _transpile(tmp_path: Path, name: str, src: str) -> str:
    f90 = tmp_path / f"{name}.f90"
    out = tmp_path / f"out_{name}"
    f90.write_text(src, encoding="utf-8")
    old_argv = sys.argv
    try:
        sys.argv = ["alforce", str(f90), "-o", str(out), "-q"]
        rc = cli_main()
    finally:
        sys.argv = old_argv
    assert rc == 0
    return (out / f"{name}.cpp").read_text(encoding="utf-8")


def test_pure_numeric_subroutine_opts_out_all_heavy_tail_headers(tmp_path: Path) -> None:
    cpp = _transpile(
        tmp_path,
        "pure_num",
        "subroutine add_one(x)\n  real(8), intent(inout) :: x\n  x = x + 1.0d0\nend subroutine\n",
    )
    inc_pos = cpp.index('#include "runtime/common.h"')
    for macro in ("F2C_NO_POLY", "F2C_NO_NAMELIST", "F2C_NO_IO", "F2C_NO_WRITE"):
        pos = cpp.index(f"#define {macro}")
        assert pos < inc_pos


def test_print_subroutine_keeps_write_but_opts_out_io_and_namelist(tmp_path: Path) -> None:
    cpp = _transpile(
        tmp_path,
        "with_write",
        "subroutine say_hi(x)\n  integer, intent(in) :: x\n  print *, x\nend subroutine\n",
    )
    assert "#define F2C_NO_POLY" in cpp
    assert "#define F2C_NO_NAMELIST" in cpp
    assert "#define F2C_NO_IO" in cpp
    assert "#define F2C_NO_WRITE" not in cpp


def test_read_subroutine_keeps_io_and_write(tmp_path: Path) -> None:
    cpp = _transpile(
        tmp_path,
        "with_read",
        "subroutine read_it(u, x)\n  integer, intent(in) :: u\n  integer, intent(out) :: x\n  read(u, *) x\nend subroutine\n",
    )
    assert "#define F2C_NO_POLY" in cpp
    assert "#define F2C_NO_NAMELIST" in cpp
    assert "#define F2C_NO_IO" not in cpp
    assert "#define F2C_NO_WRITE" not in cpp


def test_elem_ptr_and_extent_keep_class_desc_header() -> None:
    from alforce.abi.names import runtime_opt_out_macros

    assert "F2C_NO_POLY" not in runtime_opt_out_macros("f2c::elem_ptr_of(x)", False)
    assert "F2C_NO_POLY" not in runtime_opt_out_macros("f2c::elem_extent_of(x, 0)", False)
