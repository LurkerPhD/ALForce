! gap_index_fstring_view_char.f90 — INDEX() on an assumed-length CHARACTER
! dummy argument (lowered to f2c::fstring_view) whose second argument is a
! single character produced by ACHAR(9) (lowered to a plain char).
!
!     if (index(card, ',') > 0 .or. index(card, achar(9)) > 0) then
!
! The ',' branch lowers to f2c::index(fstring_view, const char*), which
! exists; the ACHAR(9) branch lowers to f2c::index(fstring_view, char),
! which the runtime does not provide (fortran_string.h has fstring<N>+char
! and fstring_view+const char*, but no fstring_view+char) -> C++ compile
! error.
!
! Source: MYSTRAN LK1/L1A/FFIELD.f90
!
! Fortran:   PASS (prints 1 1)
! deepf2c:   FAIL (BUILD_FAIL: no matching f2c::index(fstring_view, char))
program gap_index_fstring_view_char
  implicit none
  character(len=20) :: card
  card = '12,34'
  call chk(card)
  card = '12' // achar(9) // '34'
  call chk(card)
contains
  subroutine chk(card)
    character(len=*) :: card
    integer :: r
    if (index(card, ',') > 0 .or. index(card, achar(9)) > 0) then
      r = 1
    else
      r = 0
    end if
    print *, r
  end subroutine chk
end program
