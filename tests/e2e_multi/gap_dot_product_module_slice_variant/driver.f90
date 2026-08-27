! gap_dot_product_module_slice_variant — native Fortran entry point.
! Allocates the 3-D module arrays, initializes a3, calls the converted
! subroutine, and prints a self-checking PASS/FAIL line.  Row slices are
! normalized: b3(i,j,:) = a3(i,j,:) / ||a3(i,j,:)||.
program driver
  use gap_dot_mod3, only: a3, b3
  implicit none
  integer :: i, j, k
  logical :: ok
  allocate(a3(2, 3, 4), b3(2, 3, 4))
  do k = 1, 4
    do j = 1, 3
      do i = 1, 2
        a3(i, j, k) = 10.0d0 * i + j + 0.1d0 * k
      end do
    end do
  end do
  call gap_dot_slice3()
  ok = .true.
  do k = 1, 4
    do j = 1, 3
      do i = 1, 2
        if (abs(b3(i, j, k) - a3(i, j, k) / sqrt(dot_product(a3(i, j, :), a3(i, j, :)))) > 1.0d-12) ok = .false.
      end do
    end do
  end do
  if (ok) then
    print *, 'PASS: 3D normalized slices OK'
  else
    print *, 'FAIL: got'
  end if
  print '(4f10.6)', ((b3(i, 1, k), i = 1, 2), k = 1, 4)
  deallocate(a3, b3)
end program driver
