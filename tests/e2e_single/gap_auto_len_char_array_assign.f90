! gap_auto_len_char_array_assign — assigning a word into an automatic-length
! CHARACTER dummy-array element hits an ambiguous conversion: an explicit
! CHARACTER(LEN=NLEN) :: WORDS(NMAX) dummy array (both extents from dummy
! args) degrades its element type and
!   words(num_words) = word;
! fails with "conversion from 'f2c::fstring<1>' to 'char' is ambiguous".
!
! Source: MYSTRAN UTIL/PARSE_CHAR_STRING.f90
! (CHARACTER(LEN=MWLEN) :: WORDS(MAX_WORDS); WORDS(NUM_WORDS) = WORD).
!
! Fortran:   PASS (prints AB)
! alforce:   FAIL (C++ build — ambiguous fstring<1>/char)
subroutine collect_words(words, nlen, nmax, n)
  character(len=nlen) :: words(nmax)
  integer :: nlen, nmax, n
  words(1) = 'AB'
  n = 1
end subroutine

program main
  character(len=4) :: words(2)
  integer :: n
  call collect_words(words, 4, 2, n)
  write(*,'(A)') words(1)(1:2)
end program
