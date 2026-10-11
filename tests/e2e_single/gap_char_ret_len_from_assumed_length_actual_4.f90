! gap_char_ret_len_from_assumed_length_actual_4 — discriminating variant of
! gap_char_ret_len_from_assumed_length_actual.
!
! The result length is inherited from an ASSUMED-LENGTH dummy that is bound to
! a SUBSTRING of the caller's actual:
!
!     character(len=len(s)) :: r
!     call take(up(s(1:2)))      ! s is character(len=5)
!
! A fix that reads the result length off the bound actual's SEMANTIC TYPE
! (``HirExpr.cpp_type``) — which is what answers the whole-variable and
! array-element shapes — states the WRONG width here: the substring's type
! describes its PARENT (5), while Fortran fixes the substring's own length as
! ``hi - lo + 1`` (2).  The buffer is then oversized and the hidden length
! argument is wrong, so the callee sees a space-padded 5-character result:
!
!     FAIL: len=5 [ab   ]      (expected len=2 [ab])
!
! Only the runtime length of the bound actual (``f2c::len`` over the emitted
! substring) answers this shape; the static shortcut must be restricted to the
! forms whose type IS the operand's own (a variable, an array element, a
! member, a literal).  The call is written at the program's top level on
! purpose: a substring actual of an INTENT(IN) dummy captured by a CONTAINS
! lambda trips a separate, pre-existing defect in the expression-form
! argument wrapper (it emits ``.data()`` where the const-safe adapter is
! needed), which is not this fix's subject.
!
! Fortran: PASS (prints "PASS: len=2 [ab]", exit 0)
! alforce (before the fix): FAIL (BUILD_FAIL: '_f2c_retbuf_up' was not
! declared in this scope).
module gap_mod4
  implicit none
contains

  pure function up(s) result(r)
    implicit none
    character(len=*), intent(in) :: s
    character(len=len(s)) :: r
    r = s
  end function up

  subroutine take(t)
    implicit none
    character(len=*), intent(in) :: t
    if (len(t) == 2) then
      print '(A,A,A)', 'PASS: len=2 [', trim(t), ']'
    else
      print '(A,I0,A,A,A)', 'FAIL: len=', len(t), ' [', trim(t), ']'
      call exit(1)
    end if
  end subroutine take

end module gap_mod4

program gap_char_ret_len_from_assumed_length_actual_4
  use gap_mod4
  implicit none
  character(len=5) :: s
  s = 'abcde'
  call take(up(s(1:2)))
end program gap_char_ret_len_from_assumed_length_actual_4
