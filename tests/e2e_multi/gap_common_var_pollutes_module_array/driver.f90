! gap_common_var_pollutes_module_array — native Fortran entry point.
program driver
  use gap_pollute_mod, only: me
  implicit none
  real(8) :: m1(2,2)
  integer :: i, j
  allocate(me(2,2))
  do i = 1, 2
    do j = 1, 2
      m1(i,j) = real(i + j, 8)
    enddo
  enddo
  call expand(m1)
  if (abs(me(1,1) - 2.0d0) < 1.0d-12) then
    write(6,'(a)') 'PASS'
  else
    write(6,'(a)') 'FAIL'
  endif
  write(6,'(f6.1)') me(1,1)
  write(6,'(f6.1)') me(2,2)
end program driver
