! Originating production failure:
!   corpus 016-json-fortran, stem src/json_file_module.F90, state F2C_FAIL
!   error[E030]: HIR lowering: array-valued function 'to_uni_vec': result
!               extent 'f2c::size<f2c_i4>(str)' is not a compile-time constant
!               in the caller's scope -- the hidden result descriptor cannot
!               be built
!   -> generator error, no .cpp produced
!
! Source shape (json-fortran, src/json_string_utilities.F90):
!     pure function to_uni_vec(str)
!       character(kind=CDK,len=*), dimension(:), intent(in)   :: str
!       character(kind=CK,len=len(str)), dimension(size(str)) :: to_uni_vec
!       to_uni_vec = str
!     end function to_uni_vec
! reached as a NESTED ACTUAL ARGUMENT with no assignment target of its own:
!     call me%add_string_vec(to_unicode(path), to_unicode(vec), ...)
!
! DISCRIMINATING VARIANT (see gap_array_function_result_extent_dummy and
! gap_array_function_result_extent_scalar_dummy):
!   This case keeps the caller-side assignment target OUT of the picture too
!   (`ok = all(tagged(vec) == vec)` is itself an expression context) and, more
!   importantly, makes the ELEMENT type CHARACTER with an element length that
!   is deferred on the dummy (`len=len(str)`).
!
!   The result is therefore a CHARACTER array whose element LENGTH is also a
!   compile-time-unknown-deferred quantity, not just its extent.  A fix for
!   the extent descriptor alone (sizing the hidden temporary from the call's
!   own actual) still has to answer where the element length comes from when
!   the same temporary is handed to a second call (`emit`), whose dummy is
!   assumed-shape CHARACTER as well -- the two encodings that must agree are
!   the array descriptor AND the element length, which the corpus boundary
!   crosses in the same expression.
!
! Failure mode: an array-valued function whose RESULT EXTENT is written in
! terms of one of the callee's own dummy parameters (`size(str)`) has no
! caller-side array to take the shape from when the call lands in an
! EXPRESSION CONTEXT (no assignment target).  The expression path can only
! size the hidden result temporary from the DEFINING side, so it requires the
! extent to be a literal and raises E030 instead.
!
! Structurally the caller HAS the information the lowering lacks: the actual
! argument `vec` passed to `tagged` fixes the extent as `size(vec)` in the
! caller's scope, and the CHARACTER element length as `len(vec)`.
!
! gfortran: PASS (prints alpha/beta/gamma + self-check line, exit 0)
! alforce:  FAIL (E030, no .cpp produced)
module gap_arrfn_char_extent

  implicit none

  private
  public :: show

contains

  !> Result extent is `size(str)` and element length is `len(str)` -- both
  !> written in terms of the callee's own dummy parameter.
  pure function tagged(str)
    character(len=*), dimension(:), intent(in) :: str
    character(len=len(str)), dimension(size(str)) :: tagged
    tagged = str
  end function tagged

  subroutine show(vec, ok)
    character(len=*), dimension(:), intent(in) :: vec
    logical, intent(out) :: ok
    ok = all(tagged(vec) == vec)
    ! Second expression-context use: the hidden result temporary is handed to
    ! another assumed-shape CHARACTER dummy.
    call emit(tagged(vec))
  end subroutine show

  subroutine emit(v)
    character(len=*), dimension(:), intent(in) :: v
    integer :: i
    do i = 1, size(v)
      write (*, '(a)') v(i)
    end do
  end subroutine emit

end module gap_arrfn_char_extent

program gap_arrfn_char_extent_main

  use gap_arrfn_char_extent

  implicit none

  character(len=5) :: words(3)
  logical :: ok

  words = ['alpha', 'beta ', 'gamma']
  ok = .false.
  call show(words, ok)

  if (ok) then
    write (*, '(a)') 'PASS: gap_array_function_char_result_extent'
  else
    write (*, '(a)') 'FAIL: gap_array_function_char_result_extent'
    stop 1
  end if

end program gap_arrfn_char_extent_main
