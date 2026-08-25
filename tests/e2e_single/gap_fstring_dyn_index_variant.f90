! gap_fstring_dyn_index_variant.f90 — discriminating variant of
! gap_fstring_dyn_index: INDEX() on a local automatic-length CHARACTER
! variable (CHARACTER(LEN=LEN(dummy)), lowered to f2c::fstring_dyn) with
! ALL needle shapes the runtime index() overload family must cover.
!
! The original gap only exercised the const char* needle
! (INDEX(card2, ',')).  A fix that special-cases just that shape — e.g. a
! lowering-side conversion of fstring_dyn to std::string for literal
! needles only, or a single const char* overload — would pass the original
! gap but fail here, because the fstring_dyn haystack combines with:
!   r(2) ACHAR(65)        -> plain char needle  (fstring_dyn x char)
!   r(3) card2(1:1)       -> substring std::string needle
!                            (fstring_dyn x std::string)
!   r(4) BACK=.TRUE.      -> third argument threading
!   r(5) CHARACTER(1) var -> fixed-length needle (fstring_dyn x fstring<1>)
! The authoritative fix mirrors the fstring_view overload family for
! fstring_dyn in the runtime (fortran_string.h) — every shape above then
! compiles and runs.
!
! Fortran:   PASS (prints "PASS: variant 2 1 1 4 2", exit 0)
! deepf2c:   FAIL without the fstring_dyn index overload family
!            (no matching f2c::index(fstring_dyn, char) / std::string /
!             fstring<1>)
program gap_fstring_dyn_index_variant
  implicit none
  call gap_chk('A,B,C')
end program

subroutine gap_chk(card)
  implicit none
  character(len=*) :: card
  character(len=len(card)) :: card2
  character(len=1) :: comma
  integer :: r(5)
  card2 = card
  comma = ','
  r(1) = index(card2, ',')                ! fstring_dyn x const char*
  r(2) = index(card2, achar(65))          ! fstring_dyn x char ('A')
  r(3) = index(card2, card2(1:1))         ! fstring_dyn x std::string
  r(4) = index(card2, ',', back=.true.)   ! BACK=.TRUE. threading
  r(5) = index(card2, comma)              ! fstring_dyn x fstring<1>
  if (r(1) == 2 .and. r(2) == 1 .and. r(3) == 1 .and. r(4) == 4 .and. r(5) == 2) then
    print *, 'PASS: variant 2 1 1 4 2'
  else
    print *, 'FAIL: variant', r
    stop 1
  end if
end subroutine gap_chk

