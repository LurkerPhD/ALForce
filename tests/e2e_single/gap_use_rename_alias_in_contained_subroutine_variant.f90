! Discriminating variant for gap_use_rename_alias_in_contained_subroutine.
!
! The base case has one alias, one consumer position, and a module-body
! reference as its control — so it can be turned green by proxies:
!   * special-casing the single alias spelling (`json_ck`) or the module that
!     declares the original name;
!   * resolving the alias one scope up only (contained sub) and leaving any
!     deeper nesting unresolved.
!
! This variant removes those hatches.  Same mechanism (a USE-rename alias
! whose spelling differs from the original, referenced from a unit that
! inherits the USE by host association), but:
!   * TWO distinct alias spellings — `v_scale => RK` and `v_len => IK` — so a
!     spelling-specific patch leaves the other one failing;
!   * the failing references sit in TWO depths: the contained subroutine
!     (`report`, whose host module carries the USE) and a nested internal
!     procedure (`inner`, two levels down);
!   * the aliases are consumed in an expression operand, an arithmetic
!     operand, and a KIND selector of a declaration, so fixing one consumer
!     position leaves the others untyped (H008);
!   * the module body keeps a control reference (`body_n = v_scale`), which
!     resolves today and must keep resolving.
!
! Reaching the values therefore requires the general rule: a USE-rename alias
! introduced in a host unit denotes the original entity in the USEd module
! for the host AND for every unit that host-associates it (F2018 19.3.1).
!
! Fortran: PASS (gfortran/ifort, i4 and i8 — prints `x= 8.00 n=4` then
!          `SELF-CHECK PASS`, exit 0, empty stderr)
! alforce: FAIL (error[H007] for 'report' and 'inner' + error[H008])

module v_kinds_mod
  implicit none
  integer, parameter, public :: IK = 4
  integer, parameter, public :: RK = 8
end module v_kinds_mod

module v_facade_mod
  use v_kinds_mod, only: v_scale => RK, v_len => IK
  implicit none
  public
end module v_facade_mod

module v_consumer_mod
  use v_facade_mod
  implicit none
  private
  public :: report

  ! CONTROL: the same aliases referenced in the module body resolve today.
  real, parameter :: body_n = v_scale

contains

  subroutine report(ok)
    logical, intent(out) :: ok
    real(v_scale) :: x
    integer :: n
    x = v_scale
    n = v_len
    call inner()
    write (*, '(A,F5.2,A,I0)') 'x=', x, ' n=', n
    ok = (x == body_n) .and. (n == v_len)
  contains
    ! Two levels down from the unit that carries the USE.
    subroutine inner()
      real(v_scale) :: y
      y = v_scale - 4.0
      if (y /= 4.0) write (*, '(A,F5.2)') 'y=', y
    end subroutine inner
  end subroutine report

end module v_consumer_mod

program v_main
  use v_consumer_mod, only: report
  implicit none
  logical :: ok
  call report(ok)
  if (ok) then
     write (*, '(A)') 'SELF-CHECK PASS'
  else
     write (*, '(A)') 'SELF-CHECK FAIL'
  end if
end program v_main
