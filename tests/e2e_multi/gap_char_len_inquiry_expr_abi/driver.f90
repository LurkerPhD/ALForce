! gap_char_len_inquiry_expr_abi — native Fortran entry point.  Fills TSET
! with 2-char values and calls the converted consumer, which prints them.
program driver
  use dof_m, only: tset
  implicit none
  tset(1,1) = 'SG'
  tset(1,2) = 'SB'
  tset(1,3) = 'L'
  call consumer
  write(6,*) 'PASS'
end program driver
