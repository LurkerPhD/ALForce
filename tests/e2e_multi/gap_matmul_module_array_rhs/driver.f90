! gap_matmul_module_array_rhs — native Fortran entry point.
program driver
  use gap_matmul_rhs_mod, only : alpvec
  implicit none
  double precision :: t1(6,6)
  integer :: i, j
  do i = 1, 6
    do j = 1, 6
      t1(i,j) = 0.0d0
    end do
  end do
  t1(1,1) = 2.0d0
  do j = 1, 4
    do i = 1, 6
      alpvec(i,j) = 1.0d0
    end do
  end do
  call rotate_axes(t1)
  write(6, '(3es24.16)') alpvec(1,1), alpvec(2,1), alpvec(6,4)
end program driver
