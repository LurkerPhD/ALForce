"""Guarded derived-type subcomponent cleanup and finalization must respect component guards.

Provenance:
  - ``build_openfast`` (``benchmark/032-openfast/openfast``):
    ``modules/nwtc-library/src/ModMesh_Mapping.f90`` declares ``MeshMapType``
    with a conditionally compiled derived-type component::

      TYPE, PUBLIC :: MeshMapType
         TYPE(MeshType) :: Lumped_Points_Src
      #ifdef MESH_DEBUG
         TYPE(MeshType) :: Lumped_Points_Dest
      #endif
         ...
      END TYPE MeshMapType

    where ``MeshType`` contains multiple ``ALLOCATABLE`` array components.
  - While ``ModMesh_Mapping.h`` correctly emits ``lumped_points_dest`` (and its
    copy-assignment statement) under ``#ifdef MESH_DEBUG``,
    ``emit_finalize_and_dealloc_subcomponents`` and ``emit_finalize_object`` in
    ``src/alforce/lowering/bound_final.py`` call
    ``guarded_case_value_or_none(mgv, g, program.guard_arena())``, discarding
    the component's own preprocessor guard.
  - Consequently, scope-exit cleanup (and ``INTENT(OUT)`` reset) for an
    unconditional ``TYPE(MeshMapType)`` variable unconditionally emits
    ``if (f2c::allocated(v.lumped_points_dest.force)) { ...deallocate(); }``,
    failing C++ compilation whenever ``MESH_DEBUG`` is not defined::

      error: 'struct meshmaptype' has no member named 'lumped_points_dest'
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.cpp_ir.emitter import CppEmitter
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INCLUDE = REPO_ROOT / "src" / "alforce"

NESTED_SUBCOMP_SRC = """\
module m_guarded_nested_subcomp
  implicit none
  type, public :: mesh_t
    integer, allocatable :: force(:)
  end type mesh_t

  type, public :: map_t
    type(mesh_t) :: lumped_src
#ifdef MESH_DEBUG
    type(mesh_t) :: lumped_dest
#endif
  end type map_t
contains
  subroutine run_local(n, total)
    integer, intent(in) :: n
    integer, intent(out) :: total
    type(map_t) :: local_map
    allocate(local_map%lumped_src%force(n))
    local_map%lumped_src%force = 1
    total = sum(local_map%lumped_src%force)
#ifdef MESH_DEBUG
    allocate(local_map%lumped_dest%force(n))
    local_map%lumped_dest%force = 2
    total = total + sum(local_map%lumped_dest%force)
#endif
  end subroutine run_local
end module m_guarded_nested_subcomp
"""

DIRECT_ALLOC_AND_INTENT_OUT_SRC = """\
module m_guarded_direct_alloc
  implicit none
  type, public :: box_t
    integer, allocatable :: base(:)
#ifdef EXTRA_BUF
    integer, allocatable :: extra(:)
#endif
  end type box_t
contains
  subroutine reset_box(b, n)
    type(box_t), intent(out) :: b
    integer, intent(in) :: n
    type(box_t) :: tmp
    allocate(tmp%base(n))
    tmp%base = 3
    allocate(b%base(n))
    b%base = tmp%base
#ifdef EXTRA_BUF
    allocate(tmp%extra(n))
    tmp%extra = 4
    allocate(b%extra(n))
    b%extra = tmp%extra
#endif
  end subroutine reset_box
end module m_guarded_direct_alloc
"""

GUARDED_FINAL_SUBCOMP_SRC = """\
module m_guarded_final_subcomp
  implicit none
  integer, public :: fin_hits = 0

  type, public :: tracked_t
    integer :: val = 0
  contains
    final :: destroy_tracked
  end type tracked_t

  type, public :: holder_t
    integer :: tag = 0
#ifdef WITH_TRACKED
    type(tracked_t) :: dbg
#endif
  end type holder_t
contains
  subroutine destroy_tracked(self)
    type(tracked_t), intent(inout) :: self
    fin_hits = fin_hits + self%val
  end subroutine destroy_tracked

  subroutine touch_holder(tag_val)
    integer, intent(in) :: tag_val
    type(holder_t) :: h
    h%tag = tag_val
#ifdef WITH_TRACKED
    h%dbg%val = tag_val
#endif
  end subroutine touch_holder
end module m_guarded_final_subcomp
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
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"gfortran syntax check failed ({extra_flags}):\n{res.stderr}"


def _emit_and_check_cpp(
    tmp_path: Path,
    filename: str,
    source: str,
    macro_name: str,
) -> tuple[str, str]:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    _check_gfortran_syntax(tmp_path, src, extra_flags=[])
    _check_gfortran_syntax(tmp_path, src, extra_flags=[f"-D{macro_name}"])

    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = _make_ctx()
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": [parsed]},
        fail_fast=False,
    )
    assert res.ok, list(res.diagnostics.errors())

    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None and len(cpp_units) == 1
    tu = cpp_units[0]
    emitter = CppEmitter()
    hdr_text = emitter.emit_header(tu)
    cpp_text = emitter.emit_translation_unit(tu)

    out_dir = tmp_path / "cpp_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(filename).stem
    (out_dir / f"{stem}.h").write_text(hdr_text, encoding="utf-8")
    cpp_path = out_dir / f"{stem}.cpp"
    cpp_path.write_text(cpp_text, encoding="utf-8")

    gxx = shutil.which("g++")
    if gxx is None:
        pytest.skip("g++ is required for C++ syntax validation")

    for extra_flags in ([], [f"-D{macro_name}"]):
        cmd = [
            gxx,
            "-std=c++17",
            "-fsyntax-only",
            "-DF2C_ABI_GFORTRAN",
            "-DF2C_COMPILER_GFORTRAN",
            "-DF2C_FC_GFORTRAN",
            "-DF2C_NO_BLAS",
            f"-I{RUNTIME_INCLUDE}",
            f"-I{out_dir}",
            *extra_flags,
            str(cpp_path),
        ]
        cc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert cc.returncode == 0, (
            f"g++ syntax check failed with flags={extra_flags}:\n{cc.stderr}\n"
            f"--- header ---\n{hdr_text}\n--- cpp ---\n{cpp_text}"
        )
    return hdr_text, cpp_text


def test_guarded_nested_subcomp_exit_cleanup_compiles_both_configs(tmp_path: Path) -> None:
    """ModMesh_Mapping pattern: guarded nested derived-type member with allocatable fields."""
    _hdr, cpp = _emit_and_check_cpp(
        tmp_path,
        "m_guarded_nested_subcomp.F90",
        NESTED_SUBCOMP_SRC,
        "MESH_DEBUG",
    )
    assert "lumped_dest.force.deallocate()" in cpp
    assert "MESH_DEBUG" in cpp


def test_guarded_direct_allocatable_member_and_intent_out_cleanup(tmp_path: Path) -> None:
    """Guarded direct allocatable member must be guarded in both scope-exit and INTENT(OUT) cleanup."""
    _hdr, cpp = _emit_and_check_cpp(
        tmp_path,
        "m_guarded_direct_alloc.F90",
        DIRECT_ALLOC_AND_INTENT_OUT_SRC,
        "EXTRA_BUF",
    )
    assert "extra.deallocate()" in cpp
    assert "EXTRA_BUF" in cpp


def test_guarded_finalizable_subcomp_exit_cleanup(tmp_path: Path) -> None:
    """Guarded finalizable derived-type member must be guarded in emit_finalize_object."""
    _hdr, cpp = _emit_and_check_cpp(
        tmp_path,
        "m_guarded_final_subcomp.F90",
        GUARDED_FINAL_SUBCOMP_SRC,
        "WITH_TRACKED",
    )
    assert "destroy_tracked" in cpp
    assert "WITH_TRACKED" in cpp
