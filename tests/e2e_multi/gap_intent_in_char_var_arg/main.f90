! gap_intent_in_char_var_arg — main.f90 (test driver)
!
! Mirrors benchmarks/MYSTRAN/Source/LK9/L92/OFP1.f90 (program-level
! driver that calls CALC_ELEM_STRAINS with plain CHARACTER(1) locals).
!
! Fortran:   PASS (calls GAP_CALLER, prints 'GAP ALL OK')
! deepf2c:   FAIL (C++ build error is in caller.cpp, see caller.f90)
program gap_intent_char_main
  implicit none
  integer :: size_allocated, num1, num_femap_rows
  character(1) :: write_ogel, write_femap
  size_allocated = 10
  num1 = 0
  num_femap_rows = 5
  write_ogel = 'Y'
  write_femap = 'N'
  call gap_caller(size_allocated, num1, num_femap_rows, write_ogel, write_femap)
  if (num1 == 1) then
    print *, 'GAP ALL OK'
  else
    print *, 'GAP FAIL: final NUM1=', num1
  end if
end program gap_intent_char_main
