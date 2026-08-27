! gap_module_row_slice_assign_1d_variant — native Fortran entry point.
! Allocates the module arrays, initializes grid_snorm2, calls the
! converted subroutine, and prints a self-checking PASS/FAIL line.
program driver
  use gap_row_slice_mod2, only: grid_snorm2, out_arr2
  implicit none
  integer :: i
  allocate(grid_snorm2(3, 3), out_arr2(2, 2))
  grid_snorm2(1, :) = (/ 1.0d0, 2.0d0, 3.0d0 /)
  grid_snorm2(2, :) = (/ 4.0d0, 5.0d0, 6.0d0 /)
  grid_snorm2(3, :) = (/ 7.0d0, 8.0d0, 9.0d0 /)
  call gap_row_slice_assign_2d()
  ! grid_snorm2(1:2, 2:3) = [[2, 3], [5, 6]] in Fortran (i,j) order
  if (abs(out_arr2(1,1) - 2.0d0) < 1.0d-12 .and. &
      abs(out_arr2(2,1) - 5.0d0) < 1.0d-12 .and. &
      abs(out_arr2(1,2) - 3.0d0) < 1.0d-12 .and. &
      abs(out_arr2(2,2) - 6.0d0) < 1.0d-12) then
    print *, 'PASS: 2-D section assignment OK'
    do i = 1, 2
      print '(2f8.2)', out_arr2(i, :)
    end do
  else
    print *, 'FAIL: got'
    do i = 1, 2
      print '(2f8.2)', out_arr2(i, :)
    end do
  end if
  deallocate(grid_snorm2, out_arr2)
end program driver
