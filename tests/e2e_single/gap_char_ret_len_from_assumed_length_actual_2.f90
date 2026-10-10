! gap_char_ret_len_from_assumed_length_actual_2 — discriminating variant of
! gap_char_ret_len_from_assumed_length_actual.
!
! The base case sizes the hidden result buffer from a SINGLE runtime length
! (the actual's own hidden length argument):
!     character(len=len(s)) :: r
! This variant derives the result length from a BINARY expression over TWO
! assumed-length dummies:
!     character(len=len(a)+len(b)) :: r
! which is the other real shape in the same corpus —
! json_string_utilities' `ucs4_join_default(ucs4_str,def_str)` declares
! `character(kind=CK,len=(len(ucs4_str)+len(def_str))) :: res` and is called
! the same way (its result used as an actual argument).  A fix that only
! special-cases a single dummy's length, or that matches on "result type is a
! view over one argument", cannot size this buffer and the same undeclared
! `_f2c_retbuf_...` reference remains:
!     error: '_f2c_retbuf_join' was not declared in this scope
!
! Fortran: PASS (prints "PASS: len=5 [abcde]", exit 0)
! alforce: FAIL (BUILD_FAIL: '_f2c_retbuf_join' was not declared in scope)
module gap_mod2
  implicit none
contains

  pure function join(a, b) result(r)
    implicit none
    character(len=*), intent(in) :: a, b
    character(len=len(a)+len(b)) :: r
    r = a // b
  end function join

  subroutine take(t)
    implicit none
    character(len=*), intent(in) :: t
    if (len(t) == 5) then
      print '(A,A,A)', 'PASS: len=5 [', trim(t), ']'
    else
      print '(A,I0,A)', 'FAIL: len=', len(t), ' (expected 5)'
      call exit(1)
    end if
  end subroutine take

end module gap_mod2

program gap_char_ret_len_from_assumed_length_actual_2
  use gap_mod2
  implicit none
  character(len=3) :: x
  character(len=2) :: y
  x = 'abc'
  y = 'de'
  call outer(x, y)
contains
  subroutine outer(p, q)
    implicit none
    character(len=*), intent(in) :: p, q
    call take(join(p, q))
  end subroutine outer
end program gap_char_ret_len_from_assumed_length_actual_2
