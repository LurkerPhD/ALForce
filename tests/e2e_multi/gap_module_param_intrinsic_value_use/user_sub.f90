! gap_module_param_intrinsic_value_use — consumer of params_mod's
! intrinsic-valued module PARAMETER.  See params_mod.f90 for the full
! analysis; this file references `nbase` from an expression
! (`print *, nbase`) and alforce emits the bare identifier.
!
! Note `v(nbase)` (a declaration bound) is folded — the defect is the
! expression-position reference, not the parameter's value.
!
! The expected value is re-derived from the SAME inquiry the module used
! rather than pinned to a literal: `precision(1.0)` is 6 in the i4
! configurations and 15 in i8 (whose flags also include -fdefault-real-8),
! so `nbase` is 12 or 21.  A literal 12 made this fixture's own Fortran
! REFERENCE report FAIL under i8, independently of the conversion.
module user_mod
  use params_mod
  implicit none
  real :: v(nbase)
contains
  subroutine p()
    v = 0.0
    if (nbase == precision(1.0) + 6 .and. size(v) == nbase) then
      print '(A,I0,A,I0)', 'PASS: nbase=', nbase, ' size=', size(v)
    else
      print '(A,I0,A,I0)', 'FAIL: nbase=', nbase, ' size=', size(v)
      call exit(1)
    end if
  end subroutine p
end module user_mod
