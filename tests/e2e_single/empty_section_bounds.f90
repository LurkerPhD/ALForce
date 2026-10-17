! A 1-D section whose bounds run against its stride is EMPTY: `x(5:1)` with
! the default step denotes zero elements, so LBOUND is 1 and UBOUND is 0.
!
! The section's element count is one property with one rule (the runtime's
! `section_count`), but the 1-D slice proxy computed `(hi - lo) / step + 1`
! on its own and got -3 here.  The proxy then materialised those -3 elements
! into a freshly built array, whose size reached the container as a huge
! unsigned value and aborted the program with `std::length_error`
! (gap_dg_bound_3, gap_dg_shape_4, gap_dg_dependent_decls_1, gap_dg_pr65450).
!
! Measured against gfortran 15.2: LBOUND(x(5:1)) is 1 and UBOUND(x(5:1)) is 0.
! The `ANY(...)` form is used because LBOUND/UBOUND of a rank-1 array is a
! rank-1 result here.
program empty_section_bounds
  implicit none
  real :: x(10)
  integer :: nbad

  nbad = 0
  x = 0.0

  if (any(lbound(x(5:1)) /= 1)) nbad = nbad + 1
  if (any(ubound(x(5:1)) /= 0)) nbad = nbad + 1
  if (any(lbound(x(5:5)) /= 1)) nbad = nbad + 1
  if (any(ubound(x(5:5)) /= 1)) nbad = nbad + 1

  print '(A,I3)', 'bad=', nbad
  if (nbad /= 0) stop 1
end program empty_section_bounds
