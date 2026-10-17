! ------------------------------------------------------------------------
! Mechanism: a free-format ``.f90`` whose statement begins in column 1 with
! the keyword CLASS was classified as FIXED format by the content sniff,
! read as a fixed-format comment line, and the file's text from there on
! was cut and re-lexed — the preceding module survived only as an implied
! program's declarations and conversion died on a variable of base TYPE
! (type_mapping E013).  CLASS is the tenth Fortran keyword that can open a
! statement; the sniff's exclusion list held the other nine.
!
! gfortran.dg/class_35.f90 is this file shape (``class(two_three),
! allocatable :: a1`` in column 1 of an implied program).
! ------------------------------------------------------------------------
module m
  type t
    integer :: i
  end type t
end module m

use m
class(t), allocatable :: a

allocate(a)
a%i = 7
print *, a%i
end
