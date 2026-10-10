! gap_char_ret_len_from_assumed_length_actual — a CHARACTER-valued MODULE
! function whose result length is inherited from an ASSUMED-LENGTH dummy
! (character(len=*), character(len=len(s)) :: r) is called in an argument
! position, i.e. as an actual argument of another call:
!
!     call take(ucase(p))          ! p is character(len=*), intent(in)
!
! alforce cannot statically size the hidden result buffer, so
! _lower_char_ret_call falls back to emitting a reference to a temporary
! named `_f2c_retbuf_<fn>` that is never declared anywhere:
!
!     auto _f2c_cat_1 = F2C_ABI_MODULE(gap_mod, ucase)(_f2c_retbuf_ucase, 0,
!                                                       p.data(), _f2c_len_p_safe);
!
! g++ rejects the translation unit with
!     error: '_f2c_retbuf_ucase' was not declared in this scope
!
! Source: benchmarks/016-json-fortran/json-fortran (the whole corpus is
! converted at once; the baseline full-C++ sweep fails to build).
! There is no single culprit stem: the largest error class in the sweep is
! the 120 `_f2c_retbuf_to_uni` references in src/json_value_module.cpp plus
! the ~110 `_f2c_retbuf_ucs4_join_default_*` references in the same file.
! Both are this fallback: json_string_utilities' `to_uni(str)` declares
! `character(len=len(str)) :: to_uni` and json_value_module calls it as
! `call json%info(p,to_unicode(path),found,...)` from wrappers whose `path`
! is an assumed-length dummy — exactly this shape.
!
! The length IS well defined at run time: it is the hidden length argument
! of the actual (`_f2c_len_p`), so the buffer can be sized from the call's
! own length argument instead of falling back to an undeclared name.
!
! Fortran: PASS (prints "PASS: len=3 [abc]", exit 0)
! alforce: FAIL (BUILD_FAIL: '_f2c_retbuf_ucase' was not declared in scope)
module gap_mod
  implicit none
contains

  pure function ucase(s) result(r)
    implicit none
    character(len=*), intent(in) :: s
    character(len=len(s)) :: r
    r = s
  end function ucase

  subroutine take(t)
    implicit none
    character(len=*), intent(in) :: t
    if (len(t) == 3) then
      print '(A,A,A)', 'PASS: len=3 [', trim(t), ']'
    else
      print '(A,I0,A)', 'FAIL: len=', len(t), ' (expected 3)'
      call exit(1)
    end if
  end subroutine take

end module gap_mod

program gap_char_ret_len_from_assumed_length_actual
  use gap_mod
  implicit none
  character(len=3) :: x
  x = 'abc'
  call outer(x)
contains
  subroutine outer(p)
    implicit none
    character(len=*), intent(in) :: p
    call take(ucase(p))
  end subroutine outer
end program gap_char_ret_len_from_assumed_length_actual
