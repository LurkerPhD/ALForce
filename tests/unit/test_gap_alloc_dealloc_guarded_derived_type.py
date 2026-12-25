"""Tests for ALLOCATE/DEALLOCATE on derived types with multiple guarded definitions.

Provenance:
  - benchmark/015-wannier90/wannier90/src/error_base.F90:63

Root cause:
  _resolve_alloc_item_target() in src/alforce/lowering/_stmt_alloc_ptr.py calls
  guarded_comp_type_or_none(decls[0].type, t_node.source_guard, arena) without
  splitting across guarded DerivedTypeExpr TypeIDs. When a derived type has
  multiple definitions (e.g. `#ifdef W90DEV / contains / final :: on_final /
  #endif` or `#ifdef FOO / type :: t ... #else / type :: t ... #endif`),
  guarded_comp_type_or_none raises ValueError: conflicting component TypeExpr
  categories, and DEALLOCATE would also need distinct per-guard finalization.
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


def test_allocate_and_deallocate_guarded_final_type(tmp_path: Path) -> None:
    src = tmp_path / "gap_alloc_dealloc_guarded_final.F90"
    src.write_text(
        "module m_err\n"
        "  implicit none\n"
        "  integer :: fin_count = 0\n"
        "  type :: w90_error_type\n"
        "    integer :: code\n"
        "    character(len=32) :: message\n"
        "#ifdef W90DEV\n"
        "  contains\n"
        "    final :: on_final\n"
        "#endif\n"
        "  end type w90_error_type\n"
        "contains\n"
        "  subroutine on_final(err)\n"
        "    type(w90_error_type), intent(inout) :: err\n"
        "    fin_count = fin_count + 1\n"
        "  end subroutine on_final\n"
        "  subroutine set_err(err)\n"
        "    type(w90_error_type), allocatable, intent(out) :: err\n"
        "    allocate(err)\n"
        "    err%code = 7\n"
        "    err%message = 'ok'\n"
        "  end subroutine set_err\n"
        "end module m_err\n"
        "program main\n"
        "  use m_err\n"
        "  implicit none\n"
        "  type(w90_error_type), allocatable :: e\n"
        "  call set_err(e)\n"
        "  if (.not. allocated(e)) error stop 1\n"
        "  if (e%code /= 7) error stop 2\n"
        "  if (trim(e%message) /= 'ok') error stop 3\n"
        "  deallocate(e)\n"
        "#ifdef W90DEV\n"
        "  if (fin_count < 1) error stop 4\n"
        "#else\n"
        "  if (fin_count /= 0) error stop 5\n"
        "#endif\n"
        "end program main\n",
        encoding="utf-8",
    )
    _run_and_exec(tmp_path, src, [[], ["-DW90DEV"]])


def test_allocate_and_deallocate_two_def_guarded_type(tmp_path: Path) -> None:
    src = tmp_path / "gap_alloc_dealloc_two_def.F90"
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
        "end module m_two\n"
        "program main\n"
        "  use m_two\n"
        "  implicit none\n"
        "  type(t), allocatable :: v\n"
        "  allocate(v)\n"
        "  v%x = 5\n"
        "  if (v%x /= 5) error stop 1\n"
        "  deallocate(v)\n"
        "end program main\n",
        encoding="utf-8",
    )
    _run_and_exec(tmp_path, src, [[], ["-DFOO"]])
