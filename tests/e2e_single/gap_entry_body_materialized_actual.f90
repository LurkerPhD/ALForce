! An ENTRY body that materializes a call argument from a parenthesized
! expression.
!
! A parenthesized actual is an EXPRESSION, not a designator (F2018 R1520), so
! its value is copied into a temporary across the call.  The lowering
! registers that temporary on the `LowerContext`'s pending list, and EVERY
! statement loop is responsible for emitting it before the statement that
! names it — that is how the temporary becomes a declaration.
!
! The ENTRY body loop did not do this.  An ENTRY divides the executable part
! of a subprogram (F2018 12.5.2.4), and its statements are lowered by a
! separate loop from the parent's; that loop extended the body with each
! statement's result and never consulted the pending list, so the temporary
! was registered and then dropped.  The emitted call named `_f2c_paren_N` and
! no such variable was declared anywhere in the translation unit:
!
!   error: '_f2c_paren_1' was not declared in this scope
!
! Measured on NASTRAN-95's mis/xrecps.f, whose `ENTRY INITCO` body holds
! `BLANK = RSHIFT(KBMSK1(8),(3*NBPC+SFTM))`.
!
! The case asserts the printed VALUE, so a fix that declared the temporary
! but wired the wrong expression into it still fails.
module m
  implicit none
  integer :: nbpc, sftm, k8, blank
end module

subroutine s
  use m
  integer :: r
  return
entry t
  blank = rshift(k8, (3*nbpc + sftm))
  print '(I0)', blank
  return
contains
  integer function rshift(v, n)
    integer, intent(in) :: v, n
    rshift = v - n
  end function
end subroutine

program entry_temp
  use m
  nbpc = 2
  sftm = 1
  k8 = 100
  call t
end program
