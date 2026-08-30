! gap_char_dummy_shadow_module_array — a CONTAINS-internal dummy whose name
! shadows a USE-imported module ALLOCATABLE CHARACTER array, forwarded to an
! external procedure.  host.f90 is converted to C++.
!
! Source: benchmarks/MYSTRAN/Source/LK9/L92/GP_FORCE_BALANCE_PROC.f90
!   CALL WRITE_OGF3(..., TITLE, SUBTITLE, LABEL, ...) from OUTPUT2_WRITE_OGF
!   (CONTAINS internal).  The dummy TITLE/LABEL shadow MODEL_STUF::TITLE(:)/
!   LABEL(:) (ALLOCATABLE CHARACTER arrays) in the host unit; lowering
!   classifies the actual by NAME via external_module_var_is_descriptor →
!   emits title.base()/label.base() on a f2c::fstring<128> (which has no
!   .base() member) → BUILD_FAIL:
!     GP_FORCE_BALANCE_PROC.cpp:304: error: 'class f2c::fstring<128>' has no
!     member named 'base'
!
! Prod cycle: GP_FORCE_BALANCE_PROC  Failure: BUILD_FAIL
subroutine host
  use gap_shadow_mod
  implicit none

  ! Touch the imported module array once so the USE import is recorded.
  call inner(title(1))
contains
  subroutine inner(title)
    character(len=128), intent(in) :: title
    call callee(title)
  end subroutine inner
end subroutine host
