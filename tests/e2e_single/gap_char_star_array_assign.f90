! gap_char_star_array_assign — assumed-length CHARACTER(LEN=*) character
! ARRAY dummy argument (extent from dummy NSIZE) loses its array dimension
! during lowering: it becomes a single f2c::fstring_view, so element
! assignment CARRAY(N) = CDUM (CDUM an automatic-length
! CHARACTER(LEN=LEN(CARRAY)) local, lowered to f2c::fstring_dyn) is emitted
! verbatim as
!     carray(n) = cdum;
! and g++ rejects it (fstring_view has no operator= taking fstring_dyn):
!   error: invalid user-defined conversion from 'f2c::fstring_dyn' to 'char'
!
! Source: MYSTRAN UTIL/SORT_INT3_CHAR2.f90
! (CHARACTER(LEN=*), INTENT(INOUT) :: CARRAY1(NSIZE);  CARRAY1(N) = CDUM1)
!
! Fortran:   PASS (swaps first/last row, prints result)
! deepf2c:   FAIL (C++ build — fstring_dyn → char conversion)
program gap_char_star_array_assign
  implicit none
  character(len=6) :: words(3)
  words(1) = 'alpha'
  words(2) = 'beta'
  words(3) = 'gamma'
  call swap_rows(words, 3)
  write(*,'(A)') words(1)
  write(*,'(A)') words(2)
  write(*,'(A)') words(3)
end program gap_char_star_array_assign

subroutine swap_rows(carray, nsize)
  implicit none
  integer :: nsize
  character(len=*) :: carray(nsize)
  character(len=len(carray)) :: cdum
  cdum = carray(1)
  carray(1) = carray(nsize)
  carray(nsize) = cdum
end subroutine swap_rows
