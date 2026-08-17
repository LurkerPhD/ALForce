! gap_dot_product_module_slice — native Fortran entry point.  Allocates the
! module arrays, initializes rsnorm, calls the converted subroutine, and
! prints a self-checking PASS/FAIL line (the C++ executable never links
! because sub.cpp fails to compile — BUILD_FAIL is the expected outcome).
program driver
  use gap_dot_mod, only: rsnorm, grid_snorm
  implicit none
  integer :: i
  allocate(rsnorm(2, 3), grid_snorm(2, 3))
  rsnorm(1, :) = (/ 1.0d0, 2.0d0, 2.0d0 /)   ! norm = 3
  rsnorm(2, :) = (/ 3.0d0, 4.0d0, 12.0d0 /)  ! norm = 13
  call gap_dot_slice()
  if (abs(grid_snorm(1,1) - 1.0d0/3.0d0) < 1.0d-12 .and. &
      abs(grid_snorm(1,2) - 2.0d0/3.0d0) < 1.0d-12 .and. &
      abs(grid_snorm(1,3) - 2.0d0/3.0d0) < 1.0d-12 .and. &
      abs(grid_snorm(2,1) - 3.0d0/13.0d0) < 1.0d-12 .and. &
      abs(grid_snorm(2,2) - 4.0d0/13.0d0) < 1.0d-12 .and. &
      abs(grid_snorm(2,3) - 12.0d0/13.0d0) < 1.0d-12) then
    print *, 'PASS: normalized vectors OK'
    do i = 1, 2
      print '(3f8.4)', grid_snorm(i, :)
    end do
  else
    print *, 'FAIL: got'
    do i = 1, 2
      print '(3f8.4)', grid_snorm(i, :)
    end do
  end if
  deallocate(rsnorm, grid_snorm)
end program driver
