! Minimal reproduction: ABS() and TRANSPOSE() applied to the difference of
! two deferred-shape ALLOCATABLE (fortran_array::slice_view) 2D sections,
! e.g. `all(abs(x(:, a:b) - x(:, c:d)) <= 0.0d0)` and
! `transpose(x(:, a:b) - x(:, c:d))`.
!
! Previously, `_materialize_section_if_needed` emitted `.to_arr_ranked<2>()`
! on compound expressions containing sections, which failed to compile when
! `slice_view - slice_view` evaluated to an `f2c::arr<double, 2>` (no
! `to_arr_ranked` member), and `ELEMENTAL_ARRAY_DIRECT` eagerly materialized
! arguments to lazy `f2c::abs(...)`.
program gap_abs_slice_view_diff
  implicit none
  real(8), allocatable :: x(:,:)
  real(8) :: t(2, 3)
  integer :: i, j

  allocate(x(3, 4))
  do j = 1, 4
    do i = 1, 3
      x(i, j) = dble(i + 10 * j)
    end do
  end do

  print *, all(abs(x(:, 3:4) - x(:, 1:2)) <= 20.0d0)
  print *, all(abs(x(:, 3:4) - x(:, 1:2)) <= 10.0d0)
  print '(F10.2)', sum(abs(x(:, 3:4) - x(:, 1:2)))
  t = transpose(x(:, 3:4) - x(:, 1:2))
  print '(6F8.2)', t
end program gap_abs_slice_view_diff
