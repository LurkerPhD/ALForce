! Writes through an explicit-shape dummy (data-pointer access, like
! SORT_INT2_REAL1 / READ_MATRIX_2 in MYSTRAN).
subroutine fill_via_shape(a)
  implicit none
  integer(4), intent(out) :: a(4)
  a(1) = 1
  a(2) = 2
  a(3) = 3
  a(4) = 4
end subroutine fill_via_shape
