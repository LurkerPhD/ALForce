! gap_char_view_concat_deferred
!
! Concatenation of an assumed-length CHARACTER dummy (CHARACTER(LEN=*), a
! ``f2c::fstring_view``) with a DEFERRED-length CHARACTER value.  Both operand
! orders are ordinary Fortran: each operand contributes its own LEN, and the
! result is the concatenation.
!
! Two spellings of the deferred-length operand appear, because the lowering
! picks by where the value lives:
!   * a runtime-length CHARACTER function result is materialized as
!     ``f2c::retbuf`` -> ``f2c::fstring_dyn`` (the 016-json-fortran
!     ``ucs4_str//to_unicode(def_str)`` pair);
!   * a deferred-length ALLOCATABLE dummy crosses the interface as
!     ``f2c::fortran_char`` (the descriptor spelling).
! Neither had an ``operator+`` against ``fstring_view``.
!
! The function result length is a runtime expression (LEN(str)), which is
! what forces the retbuf/fstring_dyn path; it is reached through a generic
! interface, where the expression-context temporary is built.

module gap_char_view_concat_deferred_m
  implicit none
  interface to_unicode
     module procedure to_uni
  end interface to_unicode
contains

  ! function result (fstring_dyn) paired with an assumed-length dummy (view)
  subroutine join_both(r1, r2, r3, s, d)
    character(len=*), intent(in)  :: s
    character(len=*), intent(in)  :: d
    character(len=*), intent(out) :: r1
    character(len=*), intent(out) :: r2
    character(len=*), intent(out) :: r3
    ! view // dyn   (assumed-length dummy // deferred-length call result)
    r1 = s // to_unicode(d)
    ! dyn // view   (deferred-length call result // assumed-length dummy)
    r2 = to_unicode(d) // s
    ! view // view  (control: already supported)
    r3 = s // s
  end subroutine join_both

  function to_uni(str) result(y)
    character(len=*), intent(in) :: str
    character(len=len(str)) :: y
    y = str
  end function to_uni

  ! deferred-length allocatable dummy (fortran_char) paired with a view, and
  ! with another deferred-length dummy (descriptor + descriptor)
  subroutine join_desc(r4, r5, r6, s, d)
    character(len=*), intent(in)  :: s
    character(len=:), allocatable, intent(in) :: d
    character(len=*), intent(out) :: r4
    character(len=*), intent(out) :: r5
    character(len=*), intent(out) :: r6
    ! descriptor // view   (fortran_char + fstring_view)
    r4 = d // s
    ! view // descriptor   (fstring_view + fortran_char)
    r5 = s // d
    ! descriptor // descriptor   (fortran_char + fortran_char)
    r6 = d // d
  end subroutine join_desc

end module gap_char_view_concat_deferred_m

program gap_char_view_concat_deferred
  use gap_char_view_concat_deferred_m
  implicit none
  character(len=40) :: r1, r2, r3, r4, r5, r6
  character(len=:), allocatable :: ad

  call join_both(r1, r2, r3, 'ABC', 'DEF')
  ad = 'GHI'
  call join_desc(r4, r5, r6, 'ABC', ad)

  if (trim(r1) /= 'ABCDEF' .or. trim(r2) /= 'DEFABC' .or. trim(r3) /= 'ABCABC') then
     write(*,'(A)') 'FAIL join_both'
     write(*,'(A)') ' r1=' // trim(r1)
     write(*,'(A)') ' r2=' // trim(r2)
     write(*,'(A)') ' r3=' // trim(r3)
     stop 1
  end if
  if (trim(r4) /= 'GHIABC' .or. trim(r5) /= 'ABCGHI' .or. trim(r6) /= 'GHIGHI') then
     write(*,'(A)') 'FAIL join_desc'
     write(*,'(A)') ' r4=' // trim(r4)
     write(*,'(A)') ' r5=' // trim(r5)
     write(*,'(A)') ' r6=' // trim(r6)
     stop 1
  end if

  write(*,'(A)') 'PASS'
end program gap_char_view_concat_deferred
