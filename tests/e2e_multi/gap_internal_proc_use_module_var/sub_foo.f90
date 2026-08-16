! gap_internal_proc_use_module_var — converted unit that imports an intrinsic
! module variable from an external (unconverted) module and references it both
! in the host body (correctly qualified) and inside an internal procedure via
! host association (loses qualification → BUILD_FAIL).
!
! Fortran:   PASS (host adds 10, internal proc adds 1 → ndofl 5 → 16)
! deepf2c:   FAIL (build: 'ndofl' was not declared in this scope, inside the
!                   lambda lowering internal subroutine bar)
subroutine foo
  use mymod, only: ndofl
  implicit none
  ndofl = ndofl + 10
  call bar()
contains
  subroutine bar
    implicit none
    ndofl = ndofl + 1
  end subroutine bar
end subroutine foo
