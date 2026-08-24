! gap_char_arr_elem_substr_clear_variant — native Fortran entry point.
! Records two element types first (etypes 1/2 must survive the later
! substring writes untouched — the whole-array-slice proxy wipes them),
! then exercises the converted unit and checks the read-back values:
!   res1: element cleared via `(1:)` → all 8 chars blank
!   res2: finite-range write `(3:5) = 'XYZ'` → 'ABXYZFGH'
program driver
  use gap_char_arr_elem_substr_clear_var_mod, only: etype
  implicit none
  character(8) :: res1, res2
  allocate(etype(3))
  etype(1) = 'HEXA8   '
  etype(2) = 'TETRA4  '
  call gap_s(3, res1, res2)
  if (res1 == '        ' .and. res2 == 'ABXYZFGH' .and. &
      etype(1) == 'HEXA8   ' .and. etype(2) == 'TETRA4  ') then
    print *, 'PASS: substring clear/write scoped to one element'
  else
    print *, 'FAIL: res1=[', trim(res1), '] res2=[', trim(res2), &
             '] e1=[', trim(etype(1)), '] e2=[', trim(etype(2)), ']'
  endif
end program driver
