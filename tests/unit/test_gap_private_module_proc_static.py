"""PRIVATE module procedures should use file-scope ``static`` linkage for -fPIC inlining.

Provenance:
  - benchmark/027-dftd4/dftd4 (``multicharge_model_eeqbc::get_cpair``,
    ``get_amat_dir_3d``, ``get_amat_rec_3d``) and benchmark/028-tblite/tblite
    (``tblite_coulomb_multipole::get_amat_sdq_dir_3d``, ``get_amat_sdq_rec_3d``,
    ``dftd3_gcp::aaux_all``, ``bint_all``, ``dsovl``, ``ssovl``).
  - Profiling showed gfortran emits PRIVATE module procedures with local
    (``t``) linkage and inlines them completely under ``-fPIC``, whereas
    ALForce emitted them as global ``extern "C"`` (``T``), blocking interprocedural
    inlining across ``-fPIC`` PLT boundaries.

Safety invariants tested here:
  - Plain PRIVATE module helpers become ``static`` in ``.cpp`` and are omitted
    from ``.h`` (compiling cleanly with ``-O2 -fPIC -shared``, producing no
    global ``T`` symbol in ``nm``).
  - PRIVATE procedures that can escape the TU MUST stay ``extern "C"``:
    1. Member of a PUBLIC generic interface
    2. Type-bound procedure (TBP) or FINAL target of a derived type
    3. BIND(C) procedure
    4. Module with a SUBMODULE or separate ``MODULE SUBROUTINE`` interface
    5. Target of a module-level procedure pointer initializer
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_PLAIN_PRIVATE_SOURCE = """\
module mod_priv_inline
  implicit none
  private
  public :: compute_sum

contains

  subroutine compute_sum(n, x, out_val)
    integer, intent(in) :: n
    real(8), intent(in) :: x(n)
    real(8), intent(out) :: out_val
    integer :: i
    real(8) :: acc, t
    acc = 0.0d0
    do i = 1, n
      call helper_step(x(i), t)
      acc = acc + t
    end do
    out_val = acc
  end subroutine compute_sum

  ! Defined AFTER caller to also verify forward static declaration ordering.
  subroutine helper_step(v, res)
    real(8), intent(in) :: v
    real(8), intent(out) :: res
    res = helper_square(v) + 1.0d0
  end subroutine helper_step

  pure real(8) function helper_square(v)
    real(8), intent(in) :: v
    helper_square = v * v
  end function helper_square

end module mod_priv_inline
"""

_ESCAPING_PRIVATE_SOURCE = """\
module mod_priv_escapes
  use iso_c_binding, only: c_double
  implicit none
  private
  public :: gen_op, box_t, fp_pub, pub_caller

  interface gen_op
    module procedure priv_gen_impl
  end interface gen_op

  type :: box_t
    real(8) :: val = 0.0d0
  contains
    procedure :: bump => priv_tbp_bump
    final :: priv_final_box
  end type box_t

  abstract interface
    subroutine cb_iface(x)
      real(8), intent(inout) :: x
    end subroutine cb_iface
  end interface

  procedure(cb_iface), pointer :: fp_pub => priv_ptr_target

contains

  subroutine pub_caller(x)
    real(8), intent(inout) :: x
    call priv_gen_impl(x)
    call priv_bind_c(x)
  end subroutine pub_caller

  subroutine priv_gen_impl(x)
    real(8), intent(inout) :: x
    x = x + 1.0d0
  end subroutine priv_gen_impl

  subroutine priv_tbp_bump(self, dx)
    class(box_t), intent(inout) :: self
    real(8), intent(in) :: dx
    self%val = self%val + dx
  end subroutine priv_tbp_bump

  subroutine priv_final_box(self)
    type(box_t), intent(inout) :: self
    self%val = 0.0d0
  end subroutine priv_final_box

  subroutine priv_bind_c(x) bind(c, name="priv_bind_c_sym")
    real(c_double), intent(inout) :: x
    x = x + 2.0d0
  end subroutine priv_bind_c

  subroutine priv_ptr_target(x)
    real(8), intent(inout) :: x
    x = x + 3.0d0
  end subroutine priv_ptr_target

end module mod_priv_escapes
"""

_SUBMODULE_PARENT_SOURCE = """\
module mod_with_submod
  implicit none
  private
  public :: sep_entry

  interface
    module subroutine sep_entry(x)
      real(8), intent(inout) :: x
    end subroutine sep_entry
  end interface

contains

  subroutine priv_used_by_submod(x)
    real(8), intent(inout) :: x
    x = x * 2.0d0
  end subroutine priv_used_by_submod

end module mod_with_submod
"""


def test_plain_private_module_procs_emit_static_and_inline_under_fpic(tmp_path: Path) -> None:
    src = tmp_path / "mod_priv_inline.f90"
    src.write_text(_PLAIN_PRIVATE_SOURCE)
    ctx, result, _ = _run_bound_pipeline(src)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(src)]
    h_text = emitted["h"]
    cpp_text = emitted["cpp"]
    (tmp_path / "mod_priv_inline.h").write_text(h_text)
    cpp_path = tmp_path / "mod_priv_inline.cpp"
    cpp_path.write_text(cpp_text)

    # Private helpers must NOT be declared in the public header, and MUST be static in .cpp.
    assert "helper_step" not in h_text, h_text
    assert "helper_square" not in h_text, h_text
    assert "compute_sum" in h_text, h_text
    assert "static void F2C_ABI_MODULE(mod_priv_inline, helper_step)" in cpp_text, cpp_text
    assert "static f2c_r8 F2C_ABI_MODULE(mod_priv_inline, helper_square)" in cpp_text, cpp_text

    # Compile as -fPIC shared object and verify no global T symbol is exported for private helpers.
    so_path = tmp_path / "libmod_priv_inline.so"
    comp = subprocess.run(
        [
            "g++", "-std=c++17", "-O2", "-fPIC", "-shared",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path), "-o", str(so_path),
        ],
        capture_output=True, text=True,
    )
    assert comp.returncode == 0, f"{comp.stderr}\n--- CPP ---\n{cpp_text}"

    nm = subprocess.run(["nm", "-g", "--defined-only", str(so_path)], capture_output=True, text=True, check=True)
    assert "compute_sum" in nm.stdout, nm.stdout
    assert "helper_step" not in nm.stdout, nm.stdout
    assert "helper_square" not in nm.stdout, nm.stdout

    # Link a small driver against the shared library and verify runtime correctness.
    drv = tmp_path / "driver.cpp"
    drv.write_text("""\
#include <cmath>
#include <cstdio>
#include "mod_priv_inline.h"
int main() {
    int n = 3;
    double x[3] = {2.0, 3.0, 4.0};
    double out = 0.0;
    F2C_ABI_MODULE(mod_priv_inline, compute_sum)(&n, x, &out);
    // (4+1) + (9+1) + (16+1) = 32.0
    if (std::fabs(out - 32.0) > 1e-12) {
        std::fprintf(stderr, "expected 32.0, got %.15g\\n", out);
        return 1;
    }
    return 0;
}
""")
    exe = tmp_path / "driver.out"
    link = subprocess.run(
        [
            "g++", "-std=c++17", "-O2",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(drv), str(so_path), f"-Wl,-rpath,{tmp_path}", "-o", str(exe),
        ],
        capture_output=True, text=True,
    )
    assert link.returncode == 0, link.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_escaping_private_module_procs_stay_extern_c(tmp_path: Path) -> None:
    src = tmp_path / "mod_priv_escapes.f90"
    src.write_text(_ESCAPING_PRIVATE_SOURCE)
    ctx, result, _ = _run_bound_pipeline(src)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(src)]
    h_text = emitted["h"]
    cpp_text = emitted["cpp"]
    (tmp_path / "mod_priv_escapes.h").write_text(h_text)
    cpp_path = tmp_path / "mod_priv_escapes.cpp"
    cpp_path.write_text(cpp_text)

    for sym in ("priv_gen_impl", "priv_tbp_bump", "priv_final_box", "priv_bind_c_sym", "priv_ptr_target"):
        assert sym in h_text, f"{sym} missing from header:\n{h_text}"
        assert f"static void F2C_ABI_MODULE(mod_priv_escapes, {sym})" not in cpp_text, cpp_text

    comp = subprocess.run(
        [
            "g++", "-std=c++17", "-O2", "-fPIC", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path), "-o", str(tmp_path / "mod_priv_escapes.o"),
        ],
        capture_output=True, text=True,
    )
    assert comp.returncode == 0, f"{comp.stderr}\n--- CPP ---\n{cpp_text}"


def test_module_with_separate_module_proc_keeps_private_extern_c(tmp_path: Path) -> None:
    src = tmp_path / "mod_with_submod.f90"
    src.write_text(_SUBMODULE_PARENT_SOURCE)
    ctx, result, _ = _run_bound_pipeline(src)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(src)]
    h_text = emitted["h"]
    cpp_text = emitted["cpp"]

    assert "priv_used_by_submod" in h_text, h_text
    assert "static void F2C_ABI_MODULE(mod_with_submod, priv_used_by_submod)" not in cpp_text, cpp_text


_GUARDED_RETURN_PRIVATE_SOURCE = """\
module mod_priv_guarded_ret
  use iso_fortran_env, only: real32, real64
  implicit none
  private
#ifdef USE_R4
  integer, parameter :: wp = real32
#else
  integer, parameter :: wp = real64
#endif
  public :: scaled_norm

contains

  pure function priv_scale(x) result(r)
    real(wp), intent(in) :: x
    real(wp) :: r
    r = x * 2.0_wp
  end function priv_scale

  subroutine scaled_norm(x, out)
    real(wp), intent(in) :: x
    real(wp), intent(out) :: out
    out = priv_scale(x) + 1.0_wp
  end subroutine scaled_norm

end module mod_priv_guarded_ret
"""


def test_private_module_function_with_guarded_return_type(tmp_path: Path) -> None:
    """PRIVATE module function with #ifdef-guarded return type must never emit `static #ifdef`."""
    src = tmp_path / "mod_priv_guarded_ret.F90"
    src.write_text(_GUARDED_RETURN_PRIVATE_SOURCE)
    ctx, result, _ = _run_bound_pipeline(src)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(src)]
    h_text = emitted["h"]
    cpp_text = emitted["cpp"]
    (tmp_path / "mod_priv_guarded_ret.h").write_text(h_text)
    cpp_path = tmp_path / "mod_priv_guarded_ret.cpp"
    cpp_path.write_text(cpp_text)

    assert "priv_scale" not in h_text, h_text
    assert "static #" not in cpp_text, cpp_text
    assert "static f2c_r4" in cpp_text and "static f2c_r8" in cpp_text, cpp_text

    # Compile cleanly under both preprocessor configurations (-O3 -fstrict-aliasing -fPIC -shared).
    for extra_flags, tag in (([], "r8"), (["-DUSE_R4"], "r4")):
        so_path = tmp_path / f"libmod_priv_guarded_ret_{tag}.so"
        comp = subprocess.run(
            [
                "g++", "-std=c++17", "-O3", "-fstrict-aliasing", "-fPIC", "-shared",
                *extra_flags,
                f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
                str(cpp_path), "-o", str(so_path),
            ],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
        )
        assert comp.returncode == 0, f"[{tag}] {comp.stderr}\n--- CPP ---\n{cpp_text}"
        nm = subprocess.run(
            ["nm", "-g", "--defined-only", str(so_path)],
            capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL,
        )
        assert "scaled_norm" in nm.stdout, nm.stdout
        assert "priv_scale" not in nm.stdout, nm.stdout
