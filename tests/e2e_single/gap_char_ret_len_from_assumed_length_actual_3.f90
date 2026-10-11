! gap_char_ret_len_from_assumed_length_actual_3 — discriminating variant of
! gap_char_ret_len_from_assumed_length_actual, sibling of the existing _2.
!
! The result length is inherited from a SINGLE dummy that is NOT the first
! actual:
!
!     character(len=len(b)) :: r      ! 1 of 2 dummies
!     call take(tail2(p, q))          ! actuals are 3 and 2 chars wide
!
! Two proxy fixes pass the base case and the _2 sibling and must fail here:
!
!   * "size the hidden buffer from the first actual" — correct only because
!     the base case's specifier (``LEN(s)``) happens to name the first dummy.
!     Here it would size the buffer at 3 instead of 2, so the callee's result
!     is space-padded to 3 and ``len(t)`` answers 3:
!         FAIL: len=3  (expected 2)
!   * "bind the specifier's operands to the actuals by POSITION (i-th LEN
!     occurrence -> i-th actual)" — identical to the first proxy for a
!     single-operand specifier.  Binding is by DUMMY NAME against the call's
!     own actual list (F2018 15.5.2.4), which is what the emitted
!     ``f2c::len<f2c_i4>(q)`` (not ``(p)``, and never the callee's ``b``)
!     states.
!
! Fortran: PASS (prints "PASS: len=2 [de]", exit 0)
! alforce (before the fix): FAIL (BUILD_FAIL: '_f2c_retbuf_tail2' was not
! declared in this scope — the declaration's length specifier is not a
! constant, so the result buffer was never sized).
module gap_mod3
  implicit none
contains

  pure function tail2(a, b) result(r)
    implicit none
    character(len=*), intent(in) :: a, b
    character(len=len(b)) :: r
    r = b
  end function tail2

  subroutine take(t)
    implicit none
    character(len=*), intent(in) :: t
    if (len(t) == 2) then
      print '(A,A,A)', 'PASS: len=2 [', trim(t), ']'
    else
      print '(A,I0,A)', 'FAIL: len=', len(t), ' (expected 2)'
      call exit(1)
    end if
  end subroutine take

end module gap_mod3

program gap_char_ret_len_from_assumed_length_actual_3
  use gap_mod3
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
    call take(tail2(p, q))
  end subroutine outer
end program gap_char_ret_len_from_assumed_length_actual_3
