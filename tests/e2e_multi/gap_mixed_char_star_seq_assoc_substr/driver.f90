! Native Fortran caller passing CHARACTER*1 buf(80) (hidden length 1)
! to a CHARACTER*(*) dummy argument, matching tests/test_mkfldsep.F90.
program gap_mixed_char_star_seq_assoc_substr
  implicit none
  character*1 buf(80)
  character(len=17), parameter :: expected = '####018005021####'
  integer :: i

  ! Case 1: else-branch blanking s(1:19) = ' ' (mirrors STOP 10 in w3emc)
  buf = 'Z'
  call fill_sep(buf, 3, 19, 5021)
  do i = 1, 19
     if (buf(i) .ne. ' ') stop 10
  end do
  if (buf(20) .ne. 'Z') stop 11

  ! Case 2: literal substring writes + internal WRITE s(8:13)
  buf = 'Z'
  call fill_sep(buf, 1, 18, 5021)
  do i = 1, 17
     if (buf(i) .ne. expected(i:i)) stop 20
  end do
  if (buf(18) .ne. char(10)) stop 21
  if (buf(19) .ne. 'Z') stop 22

  print *, 'PASS: gap_mixed_char_star_seq_assoc_substr'
end program gap_mixed_char_star_seq_assoc_substr
