! gap_char_len_inquiry_2 — converted Fortran entry point.  Calls the
! converted subroutine and prints its self-checking result ('Y' expected).
program driver
  implicit none
  character(1) :: res
  call check_opt(res)
  write(6, '(a,a1)') 'stre_opt==VONMISES? ', res
end program driver
