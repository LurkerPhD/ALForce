"""Tests for member access on derived-type targets with multiple guarded definitions.

Provenance:
  - benchmark/015-wannier90/wannier90/src/error_base.F90:53

Root cause:
  When a derived type has guarded definitions (e.g. `#ifdef W90DEV / contains /
  final :: untrapped_error / #endif` or `#ifdef FOO / type :: t ... #else /
  type :: t ... #endif`), a variable of that type has multiple guarded
  DerivedTypeExpr cases. _lower_member_expr() calls expr_type_in_domain()
  without active_guard and without splitting over guarded cases, so tgt_type
  is None and it raises ValueError: member access on non-derived type: None.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_and_exec(tmp_path: Path, src: Path, defines_list: list[list[str]]) -> tuple[str, str]:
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
    h_text = emitted["h"]
    cpp_text = emitted["cpp"]
    (tmp_path / f"{src.stem}.h").write_text(h_text, encoding="utf-8")
    cpp = tmp_path / f"{src.stem}.cpp"
    cpp.write_text(cpp_text, encoding="utf-8")

    for defines in defines_list:
        tag = "_".join(d.lstrip("-") for d in defines) or "default"
        exe = tmp_path / f"{src.stem}_{tag}"
        comp = subprocess.run(
            [
                "g++", "-std=c++17",
                f"-I{tmp_path}",
                f"-I{REPO_ROOT / 'src' / 'alforce'}",
                *defines,
                str(cpp),
                "-o", str(exe),
            ],
            capture_output=True,
            text=True,
        )
        assert comp.returncode == 0, f"g++ failed for {defines}:\n{comp.stderr}\n{cpp_text}"
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        assert run.returncode == 0, f"binary failed for {defines} (rc={run.returncode}):\n{run.stderr}"
    return h_text, cpp_text


def test_member_access_on_type_with_guarded_contains_final(tmp_path: Path) -> None:
    src = tmp_path / "gap_member_guarded_final.F90"
    src.write_text(
        "module m_err\n"
        "  implicit none\n"
        "  type :: w90_error_type\n"
        "    integer :: code\n"
        "    character(len=32) :: message\n"
        "#ifdef W90DEV\n"
        "  contains\n"
        "    final :: cleanup\n"
        "#endif\n"
        "  end type w90_error_type\n"
        "contains\n"
        "  subroutine cleanup(err)\n"
        "    type(w90_error_type), intent(in) :: err\n"
        "    if (err%code == -1) return\n"
        "  end subroutine cleanup\n"
        "  subroutine set_err(err)\n"
        "    type(w90_error_type), intent(out) :: err\n"
        "    err%code = 7\n"
        "    err%message = 'ok'\n"
        "  end subroutine set_err\n"
        "end module m_err\n"
        "program main\n"
        "  use m_err\n"
        "  implicit none\n"
        "  type(w90_error_type) :: e\n"
        "  call set_err(e)\n"
        "  if (e%code /= 7) error stop 1\n"
        "  if (trim(e%message) /= 'ok') error stop 2\n"
        "end program main\n",
        encoding="utf-8",
    )
    _h_text, cpp_text = _run_and_exec(tmp_path, src, [[], ["-DW90DEV"]])
    cleanup_body = cpp_text.split("cleanup)(", 1)[1].split("return;", 1)[0]
    assert "[&]()" not in cleanup_body, cleanup_body
    assert "err.code" in cleanup_body, cleanup_body


def test_member_access_on_two_definition_guarded_derived_type(tmp_path: Path) -> None:
    src = tmp_path / "gap_member_two_def_type.F90"
    src.write_text(
        "module m_two\n"
        "  implicit none\n"
        "#ifdef FOO\n"
        "  type :: t\n"
        "    integer :: x\n"
        "  end type t\n"
        "#else\n"
        "  type :: t\n"
        "    real(8) :: x\n"
        "  end type t\n"
        "#endif\n"
        "contains\n"
        "  subroutine fill(v)\n"
        "    type(t), intent(out) :: v\n"
        "    v%x = 3\n"
        "  end subroutine fill\n"
        "end module m_two\n"
        "program main\n"
        "  use m_two\n"
        "  implicit none\n"
        "  type(t) :: v\n"
        "  call fill(v)\n"
        "  if (v%x /= 3) error stop 1\n"
        "end program main\n",
        encoding="utf-8",
    )
    _run_and_exec(tmp_path, src, [[], ["-DFOO"]])
