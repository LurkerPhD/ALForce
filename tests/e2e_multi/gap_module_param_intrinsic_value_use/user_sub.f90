! gap_module_param_intrinsic_value_use — consumer of params_mod's
! intrinsic-valued module PARAMETER.  See params_mod.f90 for the full
! analysis; this file references `nbase` from an expression
! (`print *, nbase`) and alforce emits the bare identifier.
!
! Note `v(nbase)` (a declaration bound) is folded to 12 — the defect is the
! expression-position reference, not the parameter's value.
module user_mod
  use params_mod
  implicit none
  real :: v(nbase)
contains
  subroutine p()
    v = 0.0
    if (nbase == 12 .and. size(v) == 12) then
      print '(A,I0,A,I0)', 'PASS: nbase=', nbase, ' size=', size(v)
    else
      print '(A,I0,A,I0)', 'FAIL: nbase=', nbase, ' size=', size(v)
      call exit(1)
    end if
  end subroutine p
end module user_mod
