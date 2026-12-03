"""Unit tests for multi-arm guarded declarations in descriptor info and scope-exit cleanup."""

from __future__ import annotations

from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def test_multi_arm_save_and_allocatable_exit_cleanup(tmp_path: Path) -> None:
    """Multi-arm SAVE vs automatic derived-type exit cleanup lowers cleanly."""
    src = tmp_path / "multi_arm_save_cleanup.F90"
    src.write_text(
        """\
module m_cleanup
  implicit none
  type :: box_t
    integer, allocatable :: items(:)
  end type box_t
contains
  subroutine step_fn(out_v)
    integer, intent(out) :: out_v
#ifdef USE_SAVED
    integer, save :: cnt = 0
    type(box_t), save :: sbox
#else
    integer :: cnt
    type(box_t) :: sbox
#endif
#ifndef USE_SAVED
    cnt = 0
#endif
    cnt = cnt + 1
    out_v = cnt
  end subroutine step_fn
end module m_cleanup

program p
  use m_cleanup
  implicit none
  integer :: v
  call step_fn(v)
  print *, v
end program p
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "#ifdef USE_SAVED" in cpp
    assert "deallocate" in cpp


def test_multi_arm_host_shadowing_lowering(tmp_path: Path) -> None:
    """Conditional host shadowing with differing types lowers cleanly without GuardedValue crash."""
    src = tmp_path / "host_shadow.F90"
    src.write_text(
        """\
program p
  integer :: k
  real(8) :: r
  k = 10
  call sub(r)
  print *, int(r * 2.0d0)
contains
  subroutine sub(x)
    real(8), intent(out) :: x
#ifdef SHADOW_K
    real(8) :: k
    k = 2.5d0
#endif
    x = k
  end subroutine sub
end program p
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "#ifdef SHADOW_K" in cpp
