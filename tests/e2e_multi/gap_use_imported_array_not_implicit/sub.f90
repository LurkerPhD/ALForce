subroutine gap_sub
  use gap_mod, only: arr
  implicit none
  real :: x
  arr = (/1.0, 2.0, 3.0/)
  x = arr(1)
  print *, x
end subroutine
