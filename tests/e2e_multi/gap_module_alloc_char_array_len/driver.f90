! gap_module_alloc_char_array_len — native Fortran entry point.  Calls the
! converted subroutine and prints its self-checking result ('LEN_OK'
! expected: LEN(CROW) is the declared element length 1, valid even before
! CROW is allocated).
program driver
  implicit none
  integer :: l
  call check_len(l)
  if (l == 1) then
    write(6, '(a)') 'LEN_OK'
  else
    write(6, '(a,i0)') 'LEN_BAD=', l
  end if
end program driver
