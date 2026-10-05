! gap_char_ret_module_array_elem_arg — an auto-length CHARACTER function
! (CHARACTER(len=len(x)) :: rslt) called in an expression context (IF ==)
! whose actual argument is a MODULE-variable CHARACTER array element
! (e.g. USE OUTPUT4_MATRICES :: ACT_OU4_MYSTRAN_NAMES(I)).
! Local array elements (gap_char_ret_dyn_len_expr) and module scalar
! CHARACTER variables are fixed, but the module array element's semantic
! type is not resolved to a static length, so alforce falls back to
! emitting a reference to an undeclared `_f2c_retbuf_<fn>` temporary ->
! the generated C++ fails to compile with
! "'_f2c_retbuf_to_upper' was not declared in this scope".
!
! Source: MYSTRAN Source/LK1/L1A/EC_PARTN.f90 —
!   IF (DATA_16(1) == TO_UPPER(ACT_OU4_MYSTRAN_NAMES(I)))
!   (module OUTPUT4_MATRICES, function Source/UTIL/TO_UPPER.f90)
! Prod cycle: EC_PARTN  Failure: BUILD_FAIL
!
! Fortran: PASS (prints "PASS: match 2", exit 0)
! alforce: FAIL (BUILD_FAIL: '_f2c_retbuf_...' was not declared in this scope)
module names_mod
  implicit none
  character(len=8) :: names(3)
end module names_mod

program gap_char_ret_module_array_elem_arg
  use names_mod
  implicit none
  interface
    function to_upper(in_text) result(rslt)
      implicit none
      character(len=*) :: in_text
      character(len=len(in_text)) :: rslt
    end function to_upper
  end interface
  character(len=8) :: s
  integer :: i
  names(1) = 'Abc'
  names(2) = 'ABC'
  names(3) = 'xyz'
  s = 'ABC'
  do i = 1, 3
    if (s == to_upper(names(i))) then
      print *, 'PASS: match', i
    end if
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
