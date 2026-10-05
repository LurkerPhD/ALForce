! gap_char_ret_dyn_len_expr — a CHARACTER-valued EXTERNAL function whose RESULT
! length is inherited from an assumed-length dummy (CHARACTER(len=len(IN_TEXT))
! :: rslt) called in an expression context (no assignment LHS), e.g.
! IF (S == TO_UPPER(T)).  alforce cannot statically size the hidden result
! buffer, so it falls back to emitting a reference to an undeclared
! `_f2c_retbuf_<fn>` temporary -> the generated C++ fails to compile with
! "'_f2c_retbuf_...' was not declared in this scope".
!
! Source: MYSTRAN Source/LK1/L1A/EC_PARTN.f90 —
!   IF (DATA_16(1) == TO_UPPER(ACT_OU4_MYSTRAN_NAMES(I)))
!   (TO_UPPER: Source/UTIL/TO_UPPER.f90, interface: Interfaces/TO_UPPER_Interface.f90)
! Prod cycle: EC_PARTN  Failure: BUILD_FAIL
!
! Fortran: PASS (prints "PASS: to_upper matches", exit 0)
! alforce: FAIL (BUILD_FAIL: '_f2c_retbuf_...' was not declared in this scope)
program gap_char_ret_dyn_len_expr
  implicit none
  interface
    function to_upper(in_text) result(rslt)
      implicit none
      character(len=*) :: in_text
      character(len=len(in_text)) :: rslt
    end function to_upper
  end interface
  character(len=8) :: names(1), s
  names(1) = 'ABC'
  s = 'ABC'
  if (s == to_upper(names(1))) then
    print *, 'PASS: to_upper matches'
  else
    print *, 'FAIL: to_upper mismatch'
    stop 1
  end if
end program

function to_upper(in_text) result(rslt)
  implicit none
  character(len=*) :: in_text
  character(len=len(in_text)) :: rslt
  rslt = in_text
end function to_upper
