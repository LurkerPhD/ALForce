! gap_char_ret_module_array_elem_arg_variant — discriminating variant of
! gap_char_ret_module_array_elem_arg: an auto-length CHARACTER function
! (CHARACTER(len=len(x)) :: rslt) called in an expression context whose
! actual argument is a USE-RENAMED 2-D MODULE CHARACTER array element
! (``use names_mod, only: tbl => table`` ; ``tbl(i,j)``).
!
! A proxy fix that merely makes the char-return result-length helper
! tolerate ``CppArrayType`` (element length) — while leaving the array
! ELEMENT's semantic type mis-typed as the whole array — still needs the
! element reference to resolve through the symbol table's USE-rename alias
! and the 2-D array branch; the authoritative fix (the array element's
! semantic type is the ELEMENT type, decided by the symbol-table
! is_array/is_procedure facts) covers the alias, the multi-dim subscript
! and the hidden result buffer in one place.
!
! Fortran: PASS (prints "PASS: match 2 2", exit 0)
module names_mod2
  implicit none
  character(len=8) :: table(2, 3)
end module names_mod2

program gap_char_ret_module_array_elem_arg_variant
  use names_mod2, only: tbl => table
  implicit none
  interface
    function to_upper(in_text) result(rslt)
      implicit none
      character(len=*) :: in_text
      character(len=len(in_text)) :: rslt
    end function to_upper
  end interface
  character(len=8) :: s
  integer :: i, j
  tbl(1, 1) = 'Abc'
  tbl(1, 2) = 'ABC'
  tbl(1, 3) = 'xyz'
  tbl(2, 1) = 'aBc'
  tbl(2, 2) = 'ABC'
  tbl(2, 3) = 'XYz'
  s = 'ABC'
  do i = 1, 2
    do j = 1, 3
      if (s == to_upper(tbl(i, j))) then
        print *, 'PASS: match', i, j
      end if
    end do
  end do
end program

function to_upper(in_text) result(rslt)
  implicit none
  character(len=*) :: in_text
  character(len=len(in_text)) :: rslt
  integer :: j
  do j = 1, len(in_text)
    rslt(j:j) = in_text(j:j)
  end do
end function to_upper
