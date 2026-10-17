! ------------------------------------------------------------------------
! Mechanism: a function may be NAMED after a type keyword — nothing is
! reserved outside a type-spec (F2018 6.3.2).  The bare ``FUNCTION`` header
! consumed the name token whenever its SPELLING was a type keyword, so the
! unit reached the HIR bridge nameless and the whole file was refused
! (H001 "FUNCTION unit has no name").
!
! gfortran.dg/char_result_1..4.f90 all write ``... function double (...)``.
! The name here is ``character`` to keep the call unambiguous against the
! Fortran intrinsics of the same spelling (REAL/COMPLEX/LOGICAL are both).
! ------------------------------------------------------------------------
program main
  implicit none
  integer :: v
  v = character(3)
  print *, v
contains
  pure function character (x)
    integer, intent(in) :: x
    integer :: character
    character = x * 7
  end function character
end program main
