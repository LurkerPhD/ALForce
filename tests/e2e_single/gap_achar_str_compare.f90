! gap_achar_str_compare — ACHAR(I) lowers to static_cast<char>(I).  When a
! CHARACTER substring is compared against it (CARD(I:I) == ACHAR(9)), the
! generated code calls f2c::str_eq(fstring_view, char), but as_str_buf in
! fortran_string.h has no char overload -> C++ compile error (BUILD_FAIL).
!
! Source: MYSTRAN LK1/L1A/REPLACE_TABS_W_BLANKS.f90
! (IF (CARD(I:I) == ACHAR(9)) THEN)
!
! Fortran:   PASS (no tab in 'abcde', prints PASS)
! deepf2c:   FAIL (BUILD_FAIL: no matching function for call to 'as_str_buf(const char&)')
program gap_achar_str_compare
  implicit none
  character(len=10) :: card
  integer :: i, ntab
  card = 'abcde'
  ntab = 0
  do i = 1, len(card)
    if (card(i:i) == achar(9)) then
      ntab = ntab + 1
    endif
  enddo
  if (ntab == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL: tab found'
  endif
end program
