! A CONTAINS child's SAVEd local keeps its value across calls, and an
! integer MAXVAL over an all-masked set gives the type's own minimum.
!
! `INTEGER, SAVE :: i = 0` inside a contained procedure is saved storage in
! its own right (the child is a procedure), so `bar()` must see 2 on its
! second call — measured against gfortran 15.2:
!     sign(bar(), 1) /= 1, sign(bar(), -1) /= -2   (2nd call reads 2)
! The generated lambda kept `i` as an ordinary function local, so every call
! restarted at 0 and the second assertion read 1.
!
! MAXVAL over an all-masked INTEGER(1) array is -128 (integer MINIMUM), not
! -HUGE = -127: two's complement has one more negative value than positive.
program contains_saved_local_and_int_maxval
  implicit none
  integer(kind=1) :: a(2,2)
  logical :: m(2,2)
  integer :: nbad

  nbad = 0

  if (sign(bar(), 1) /= 1) nbad = nbad + 1
  if (sign(bar(), -1) /= -2) nbad = nbad + 1
  if (bar() /= 3) nbad = nbad + 1

  m = .false.
  a = 1_1
  if (any(maxval(a, dim=2, mask=m) /= -128)) nbad = nbad + 1
  if (any(minval(a, dim=2, mask=m) /= 127)) nbad = nbad + 1

  print '(A,I3)', 'bad=', nbad
  if (nbad /= 0) stop 1
contains
  integer function bar()
    integer, save :: i = 0
    i = i + 1
    bar = i
  end function bar
end program contains_saved_local_and_int_maxval
