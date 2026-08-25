! gap_char_ret_dyn_len_expr_variant — discriminating variant of
! gap_char_ret_dyn_len_expr.  The base gap test passes a CHARACTER array
! element (names(1)); here the CHARACTER actual argument is a derived-type
! character member (obj%name).  A fix that only special-cases the array
! element shape, or keeps looking the name up in the symbol table, cannot
! resolve the result length: the member reference (HirMemberAccess) has no
! name to look up and its symbol is the enclosing struct.  Only reading the
! argument's semantic type (HirExpr.cpp_type — the authority filled by
! ExprTypeResolutionPass) yields len=6 and sizes the hidden result buffer.
! Any proxy fix therefore fails to compile this file
! ('_f2c_retbuf_...' was not declared in this scope).
program gap_char_ret_dyn_len_expr_variant
  implicit none
  interface
    function to_upper(in_text) result(rslt)
      implicit none
      character(len=*) :: in_text
      character(len=len(in_text)) :: rslt
    end function to_upper
  end interface
  type :: box
    character(len=6) :: name
  end type
  type(box) :: b
  character(len=6) :: s
  b%name = 'AbCdEf'
  s = 'AbCdEf'
  if (s == to_upper(b%name)) then
    print *, 'PASS: to_upper member matches'
  else
    print *, 'FAIL: to_upper member mismatch'
    stop 1
  end if
end program

function to_upper(in_text) result(rslt)
  implicit none
  character(len=*) :: in_text
  character(len=len(in_text)) :: rslt
  rslt = in_text
end function to_upper
