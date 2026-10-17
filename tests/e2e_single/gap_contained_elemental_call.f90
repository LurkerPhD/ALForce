! An ELEMENTAL CONTAINS (internal) procedure called with an array actual.
!
! The call is expanded element-wise, and each element's reference must name
! the C++ lambda the child is lowered to.  The ABI spelling
! (``F2C_ABI_PROC(bar)`` = ``bar_``) names a linker symbol no scope defines,
! so the element-wise reference did not compile:
!   'bar_' was not declared in this scope; did you mean 'bar'?
!
! Both forms of the same call are exercised — the CALL statement (statement
! lowering) and the function-reference form (expression lowering) — because
! the two are separate producers of the same reference and the defect was
! present in both.
program elemental_contains_call
  implicit none
  integer, parameter :: n = 4
  integer :: i, x(n), y(n)
  x = [(i, i = 1, n)]
  call bar(x, y)
  if (any(y /= 10 * x)) stop 1
  y = 0
  y = dbl(x)
  if (any(y /= 20 * x)) stop 2
  print *, y
contains
  elemental subroutine bar(a, b)
    integer, intent(in) :: a
    integer, intent(out) :: b
    b = 10 * a
  end subroutine bar
  elemental function dbl(a) result(r)
    integer, intent(in) :: a
    integer :: r
    r = 20 * a
  end function dbl
end program elemental_contains_call
