"""Guarded derived-type members must collect expression refs and lower under their guards.

Provenance:
  - ``build_openfast`` (``benchmark/032-openfast/openfast``):
    ``modules/nwtc-library/src/NWTC_Base.f90`` defines ``DLL_Type`` with a
    conditionally compiled component::

      #ifdef FLANG_COMPILER
        TYPE(C_FUNPTR), PARAMETER :: NULL_PROC_ADDR(NWTC_MAX_DLL_PROC) = C_NULL_FUNPTR
      #endif
        TYPE DLL_Type
          ...
      #ifdef FLANG_COMPILER
          TYPE(C_FUNPTR) :: ProcAddr(NWTC_MAX_DLL_PROC) = NULL_PROC_ADDR
      #else
          TYPE(C_FUNPTR) :: ProcAddr(NWTC_MAX_DLL_PROC) = C_NULL_FUNPTR
      #endif
        END TYPE DLL_Type

  - Two gaps block transpilation and header emission:
      1. ``ReferenceInventoryPass`` (``src/alforce/passes/reference_inventory.py``)
         iterates ``source_field(child, "members")`` on ``TYPE_SPECIFICATION``
         nodes and only inspects direct ``SourceChild`` items, ignoring
         ``SourceChoice`` / ``SourceSequenceValue`` wrappers produced by
         ``#ifdef``/``#else`` around derived-type components. Consequently,
         identifier nodes inside guarded members' ``initial_value``,
         ``dimension``, ``kind_selector``, and ``length_selector`` never
         receive a ``ReferenceID``, crashing ``BoundLoweringPass`` with
         ``ValueError: identifier node missing ReferenceID``.
      2. ``_lower_bound_program_impl`` (``src/alforce/lowering/bound_unit.py``)
         takes the unconditional member fast path whenever
         ``len(active_mc) == 1 and len(active_mc[0][1].type.cases) == 1`` even
         if the single member case's guard is strictly narrower than
         ``eff_ly_guard``, passing ``eff_ly_guard`` instead of the narrowed
         guard and emitting guarded alternatives unconditionally (producing
         duplicate C++ struct members and unguarded references to
         config-guarded parameters).
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.cpp_ir.emitter import CppEmitter
from alforce.cpp_ir.nodes import CppStructMember
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INCLUDE = REPO_ROOT / "src" / "alforce"

DLL_TYPE_SRC = """\
module m_guarded_dll_member
  use, intrinsic :: iso_c_binding
  implicit none
  integer, parameter :: nproc = 5
#ifdef FLANG_COMPILER
  type(c_funptr), parameter :: null_proc_addr(nproc) = c_null_funptr
#endif
  type :: dll_t
    integer(c_intptr_t) :: file_addr = int(0, c_intptr_t)
    type(c_ptr) :: file_addr_x = c_null_ptr
#ifdef FLANG_COMPILER
    type(c_funptr) :: proc_addr(nproc) = null_proc_addr
#else
    type(c_funptr) :: proc_addr(nproc) = c_null_funptr
#endif
  end type dll_t
end module m_guarded_dll_member
"""

GUARDED_PROPS_SRC = """\
module m_guarded_member_props
  implicit none
  integer, parameter :: k4 = selected_int_kind(9)
  integer, parameter :: k8 = selected_int_kind(18)
  integer, parameter :: n_a = 3
  integer, parameter :: n_b = 4
  integer, parameter :: init_a = 11
  integer, parameter :: init_b = 22
  type :: box_t
#ifdef USE_WIDE
    integer(kind=k8) :: vals(n_a) = init_a
#else
    integer(kind=k4) :: vals(n_b) = init_b
#endif
  end type box_t
end module m_guarded_member_props
"""

GUARDED_LIT_SRC = """\
module m_guarded_member_lit
  implicit none
  type :: cfg_t
    integer :: a = 1
#ifdef ALT_INIT
    integer :: b = 2
#else
    integer :: b = 3
#endif
  end type cfg_t
end module m_guarded_member_lit
"""


def _make_ctx() -> PassContext:
    return PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })


def _check_gfortran_syntax(
    tmp_path: Path, src: Path, extra_flags: list[str] | None = None,
) -> None:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required for syntax validation")
    mod_dir = tmp_path / "mods"
    mod_dir.mkdir(parents=True, exist_ok=True)
    cmd = [gfortran, "-fsyntax-only", f"-I{mod_dir}", f"-J{mod_dir}"]
    if extra_flags:
        cmd.extend(extra_flags)
    cmd.append(str(src))
    subprocess.run(cmd, check=True)


def _check_gxx_header_syntax(
    tmp_path: Path, header_text: str, header_name: str, extra_flags: list[str] | None = None,
) -> None:
    gxx = shutil.which("g++")
    if gxx is None:
        pytest.skip("g++ is required for C++ header validation")
    hdr_path = tmp_path / header_name
    hdr_path.write_text(header_text, encoding="utf-8")
    cpp_path = tmp_path / f"check_{header_name}.cpp"
    cpp_path.write_text(f'#include "{header_name}"\n', encoding="utf-8")
    cmd = [
        gxx,
        "-std=c++17",
        "-fsyntax-only",
        f"-I{RUNTIME_INCLUDE}",
        f"-I{tmp_path}",
    ]
    if extra_flags:
        cmd.extend(extra_flags)
    cmd.append(str(cpp_path))
    subprocess.run(cmd, check=True)


def _collect_guarded_member_names(members: list[CppStructMember]) -> list[str]:
    names: list[str] = []
    for mem in members:
        if mem.guarded_arms is not None:
            for _directive, arm_members in mem.guarded_arms:
                for am in arm_members:
                    if am.guarded_arms is not None:
                        names.extend(_collect_guarded_member_names([am]))
                    elif am.name:
                        names.append(am.name)
    return names


def _run_single_file(
    tmp_path: Path,
    filename: str,
    source: str,
    *,
    gfortran_flag_sets: list[list[str]] | None = None,
) -> tuple[PassContext, object]:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    for flags in gfortran_flag_sets or [[]]:
        _check_gfortran_syntax(tmp_path, src, extra_flags=flags)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = _make_ctx()
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": [parsed]},
        fail_fast=False,
    )
    return ctx, res


def test_guarded_type_member_init_refs_and_lowering(tmp_path: Path) -> None:
    """NWTC_Base DLL_Type pattern: guarded component referencing guarded parameter."""
    ctx, res = _run_single_file(
        tmp_path,
        "m_guarded_dll_member.F90",
        DLL_TYPE_SRC,
        gfortran_flag_sets=[[]],
    )
    assert res.ok, list(res.diagnostics.errors())
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None and len(cpp_units) == 1
    tu = cpp_units[0]
    dll_defs = [sd for sd in tu.struct_defs if sd.name == "dll_t"]
    assert len(dll_defs) == 1
    dll_sd = dll_defs[0]
    uncond_proc = [
        m for m in dll_sd.members if m.guarded_arms is None and m.name == "proc_addr"
    ]
    assert not uncond_proc, "guarded proc_addr must not be emitted unconditionally"
    guarded_names = _collect_guarded_member_names(dll_sd.members)
    assert guarded_names.count("proc_addr") >= 2
    emitted_hdr = CppEmitter().emit_header(tu)
    assert "FLANG_COMPILER" in emitted_hdr


def test_guarded_type_member_selector_bounds_and_init_cpp_compile(
    tmp_path: Path,
) -> None:
    """Guarded component with parameter refs in kind, dimension, and initializer."""
    ctx, res = _run_single_file(
        tmp_path,
        "m_guarded_member_props.F90",
        GUARDED_PROPS_SRC,
        gfortran_flag_sets=[[], ["-DUSE_WIDE"]],
    )
    assert res.ok, list(res.diagnostics.errors())
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None and len(cpp_units) == 1
    tu = cpp_units[0]
    box_defs = [sd for sd in tu.struct_defs if sd.name == "box_t"]
    assert len(box_defs) == 1
    box_sd = box_defs[0]
    uncond_vals = [
        m for m in box_sd.members if m.guarded_arms is None and m.name == "vals"
    ]
    assert not uncond_vals, "guarded vals must not be emitted unconditionally"
    guarded_names = _collect_guarded_member_names(box_sd.members)
    assert guarded_names.count("vals") >= 2
    emitted_hdr = CppEmitter().emit_header(tu)
    assert "USE_WIDE" in emitted_hdr
    _check_gxx_header_syntax(tmp_path, emitted_hdr, "m_guarded_member_props.h")
    _check_gxx_header_syntax(
        tmp_path, emitted_hdr, "m_guarded_member_props.h", extra_flags=["-DUSE_WIDE"],
    )


def test_guarded_type_member_literal_init_no_duplicate_unconditional_field(
    tmp_path: Path,
) -> None:
    """Mutually exclusive guarded components must emit under preprocessor guards."""
    ctx, res = _run_single_file(
        tmp_path,
        "m_guarded_member_lit.F90",
        GUARDED_LIT_SRC,
        gfortran_flag_sets=[[], ["-DALT_INIT"]],
    )
    assert res.ok, list(res.diagnostics.errors())
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None and len(cpp_units) == 1
    tu = cpp_units[0]
    cfg_defs = [sd for sd in tu.struct_defs if sd.name == "cfg_t"]
    assert len(cfg_defs) == 1
    cfg_sd = cfg_defs[0]
    uncond_b = [m for m in cfg_sd.members if m.guarded_arms is None and m.name == "b"]
    assert not uncond_b, "guarded member b must not be emitted unconditionally"
    guarded_names = _collect_guarded_member_names(cfg_sd.members)
    assert guarded_names.count("b") >= 2
    emitted_hdr = CppEmitter().emit_header(tu)
    assert "ALT_INIT" in emitted_hdr
    _check_gxx_header_syntax(tmp_path, emitted_hdr, "m_guarded_member_lit.h")
    _check_gxx_header_syntax(
        tmp_path, emitted_hdr, "m_guarded_member_lit.h", extra_flags=["-DALT_INIT"],
    )
