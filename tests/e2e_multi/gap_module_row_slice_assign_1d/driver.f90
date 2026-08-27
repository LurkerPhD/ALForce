! gap_module_row_slice_assign_1d — native Fortran entry point.  Allocates the
! module arrays, initializes grid_snorm, calls the converted subroutine, and
! prints a self-checking PASS/FAIL line (the C++ executable never links
! because sub.cpp fails to compile — BUILD_FAIL is the expected outcome).
program driver
  use gap_row_slice_mod, only: grid_snorm, bgrid, out_arr
  implicit none
  integer :: i
  allocate(grid_snorm(3, 3), bgrid(3), out_arr(3, 3))
  grid_snorm(1, :) = (/ 1.0d0, 2.0d0, 3.0d0 /)
  grid_snorm(2, :) = (/ 4.0d0, 5.0d0, 6.0d0 /)
  grid_snorm(3, :) = (/ 7.0d0, 8.0d0, 9.0d0 /)
  bgrid = (/ 2, 3, 1 /)
  call gap_row_slice_assign()
  if (abs(out_arr(1,1) - 4.0d0) < 1.0d-12 .and. &
      abs(out_arr(1,3) - 6.0d0) < 1.0d-12 .and. &
      abs(out_arr(2,1) - 7.0d0) < 1.0d-12 .and. &
      abs(out_arr(3,3) - 3.0d0) < 1.0d-12) then
    print *, 'PASS: row-slice assignment OK'
    do i = 1, 3
      print '(3f8.2)', out_arr(i, :)
    end do
  else
    print *, 'FAIL: got'
    do i = 1, 3
      print '(3f8.2)', out_arr(i, :)
    end do
  end if
  deallocate(grid_snorm, bgrid, out_arr)
end program driver
