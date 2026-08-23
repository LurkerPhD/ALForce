! gap_module_var_slice_range_bound — native Fortran entry point
! (mirrors the Fortran caller of PARAM_CORDS_ACT_CORDS).
program gap_slice_main
  implicit none
  real :: xep(4, 2), xea(4, 2)
  integer :: i
  do i = 1, 4
    xep(i, 1) = dble(i) * 1.5
    xep(i, 2) = dble(i) * 2.5
  enddo
  call gap_slice_outer(xep, xea)
  do i = 1, 4
    write(6, '(a,i1,a,f6.1)') 'XEA(', i, ') = ', xea(i, 1)
  enddo
end program gap_slice_main
