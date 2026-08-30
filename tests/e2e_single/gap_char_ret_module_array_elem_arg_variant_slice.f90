! gap_char_ret_module_array_elem_arg_variant_slice — slice-form discriminating
! variant of gap_char_ret_module_array_elem_arg_variant: the same
! USE-renamed 2-D module CHARACTER array, referenced through a SECTION
! (``tbl(1, :)``) instead of a scalar subscript.
!
! A proxy fix that only repairs the scalar-subscript call path
! (HirFunctionCall -> _lower_function_call) — while leaving the section path
! (parser emits ArrayRef -> HirArrayRef -> _lower_array_slice) to resolve the
! USE-rename alias through the original module name — still misses
! external_module_use's LOCAL-spelling key and emits the undeclared original
! module name (``table``) for the section base.  The authoritative fix (every
! array reference path — scalar subscript, element, section — looks up
! external_module_use by the local spelling, exactly like the scalar-variable
! path external_module_var_ref) covers both forms in one place.
!
! Fortran: PASS (prints "PASS: match 2", exit 0)
module names_mod3
  implicit none
  character(len=8) :: table(2, 3)
end module names_mod3

program gap_char_ret_module_array_elem_arg_variant_slice
  use names_mod3, only: tbl => table
  implicit none
  character(len=8) :: s(3)
  integer :: j
  tbl(1, 1) = 'Abc'
  tbl(1, 2) = 'ABC'
  tbl(1, 3) = 'xyz'
  tbl(2, 1) = 'aBc'
  tbl(2, 2) = 'ABC'
  tbl(2, 3) = 'XYz'
  s = tbl(1, :)
  do j = 1, 3
    if (s(j) == 'ABC') then
      print *, 'PASS: match', j
    end if
  end do
end program
