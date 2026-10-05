! gap_fstring_dyn_index — INDEX() on a local CHARACTER variable whose declared
! length is inherited from an assumed-length dummy argument
! (CHARACTER(LEN=LEN(CARD)) :: CARD2).  alforce lowers such a variable to
! f2c::fstring_dyn, and the runtime's f2c::index() has NO fstring_dyn overload
! (only fstring<N>, fstring_view, std::string) -> the generated C++ fails to
! compile with "no matching function for call to 'index(f2c::fstring_dyn&,
! const char [2])'".
!
! Source: MYSTRAN Source/LK1/L1A/EC_PARTN.f90 —
!   COMMA_COL(1) = INDEX(CARD2, ",")   (CARD2: CHARACTER(LEN=LEN(CARD1)))
! Prod cycle: EC_PARTN  Failure: BUILD_FAIL
!
! Fortran: PASS (prints "PASS: comma cols 2 4", exit 0)
! alforce: FAIL (BUILD_FAIL: no matching f2c::index(fstring_dyn, const char*))
program gap_fstring_dyn_index
  implicit none
  call gap_chk('A,B,C')
end program

subroutine gap_chk(card)
  implicit none
  character(len=*) :: card
  character(len=len(card)) :: card2
  integer :: comma_col(2)
  card2 = card
  comma_col(1) = index(card2, ',')
  comma_col(2) = comma_col(1) + index(card2(comma_col(1)+1:), ',')
  if (comma_col(1) == 2 .and. comma_col(2) == 4) then
    print *, 'PASS: comma cols 2 4'
  else
    print *, 'FAIL: comma cols', comma_col
    stop 1
  end if
end subroutine gap_chk
