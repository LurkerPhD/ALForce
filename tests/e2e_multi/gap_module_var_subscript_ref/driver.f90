! gap_module_var_subscript_ref — native Fortran entry point.
program driver
  use gap_subscript_mod, only: sol_name, me
  implicit none
  real(8) :: m1(3,3)
  integer :: i, j
  do i = 1, 3
    do j = 1, 3
      m1(i,j) = real(i + j, 8)
    enddo
  enddo
  call expand(m1)
  if (sol_name(1:5) == 'MODES') then
    write(6,'(a)') 'PASS'
  else
    write(6,'(a)') 'FAIL'
  endif
  write(6,'(f6.1)') me(1,1)
  write(6,'(f6.1)') me(3,3)
end program driver
