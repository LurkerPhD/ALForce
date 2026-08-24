! gap_char_arr_elem_substr_clear — native Fortran entry point.  Simulates the
! MYSTRAN model build-up: several element types are recorded first (ETYPE(1),
! ETYPE(2)), then a CPENTA card is processed via bd_like(3).
program driver
  use gap_char_arr_elem_substr_clear_mod, only: etype
  implicit none
  allocate(etype(3))
  etype(1) = 'HEXA8   '
  etype(2) = 'TETRA4  '
  call bd_like(3)
  if (etype(1) == 'HEXA8   ' .and. etype(2) == 'TETRA4  ' .and. etype(3) == 'PENTA6   ') then
    print *, 'PASS: only element 3 cleared & reset'
  else
    print *, 'FAIL: etype(1)=[', trim(etype(1)), '] etype(2)=[', trim(etype(2)), '] etype(3)=[', trim(etype(3)), ']'
  endif
end program driver
