! gap_index_fstring_view_char_variant — discriminating variant: forces the
! fstring_view + char INDEX overload through a DIFFERENT intrinsic name
! (CHAR, not ACHAR) AND through the BACK=.TRUE. third argument, so a proxy
! fix fails on at least one of them:
!   1. index(card, char(9))              — kills a lowering-side rewrite
!      that special-cases the ACHAR intrinsic name only.
!   2. index(card, char(9), back=.true.) — kills a fix that adds only the
!      two-argument overload (no bool back parameter): CHAR(9) appears at
!      positions 3 and 5, so BACK must find position 5.
!
! The runtime fix is the single overload
!   f2c_integer index(const fstring_view&, char, bool back = false)
! mirroring the existing index(fstring_view, const char*) — it passes both
! branches while every name-keyed / arg-count-keyed proxy fails.
!
! Fortran:   PASS (prints 1)
! alforce:   PASS (after this fix)
program gap_index_fstring_view_char_variant
  implicit none
  character(len=20) :: card
  card = '34' // char(9) // '1' // char(9)
  call chk(card)
contains
  subroutine chk(card)
    character(len=*) :: card
    integer :: r
    ! CHAR(9) = TAB at positions 3 and 5; BACK finds the last one.
    if (index(card, char(9)) == 3 .and. index(card, char(9), .true.) == 5) then
      r = 1
    else
      r = 0
    end if
    print *, r
  end subroutine chk
end program
