! VERIFY's operands are CHARACTER(*) — either one may be written as a
! literal, an object of a different width, or a substring — and the two
! rules the (pointer, length) operand pair decides:
!
!   * SET is compared at its OWN extent: never trimmed, never padded with
!     blanks to STRING's length.
!   * An EMPTY set answers 1 (forward) but LEN(STRING) (backward).
!
! Measured against gfortran 15; the values printed below are its answers.
program verify_shapes
  implicit none
  character(len=1) :: c1
  character(len=3) :: s3
  character(len=4) :: c4

  c1 = 'E'
  s3 = 'ab '
  c4 = 'ABBA'

  print *, verify('ab', '')            ! 1
  print *, verify('abc', '', .true.)   ! 3
  print *, verify('', '')              ! 0
  print *, verify(c1, '1')             ! 1
  print *, verify(c4, 'A')             ! 2
  print *, verify(c4, 'A', .true.)     ! 3
  print *, verify(c4, 'AB')            ! 0
  print *, verify('a b', 'ab')         ! 2
  print *, verify('a b', 'ab ')        ! 0
  print *, verify(s3, '')              ! 1
  print *, verify(s3, '', .true.)      ! 3
end program verify_shapes
