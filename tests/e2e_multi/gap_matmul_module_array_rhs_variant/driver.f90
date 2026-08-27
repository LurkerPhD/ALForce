! gap_matmul_module_array_rhs_variant — native Fortran entry point.
program driver_v
  use gap_mm_rhs_mod_v, only : alpvec, w
  implicit none
  double precision :: t1(4,6), s
  integer :: i, j
  do j = 1, 6
    do i = 1, 4
      t1(i,j) = i + j*10.0d0
    end do
  end do
  do i = 1, 4
    w(i) = i*1.0d0
  end do
  call work_v(t1, s)
  write(6, '(es24.16)') alpvec(6,4)
  write(6, '(es24.16)') s
end program driver_v
