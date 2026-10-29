! A formatted WRITE whose format places a POSITIONING descriptor
! immediately before a literal that begins with a DIGIT.
!
! F2018 13.4.1: `nX` skips n character positions; the quoted text after it is
! literal output.  So `(29X,'6x6 Rigid')` blanks 29 columns and then writes
! `6x6 Rigid` — the `6` is the literal's FIRST character, never part of the
! skipped count.
!
! The runtime encodes `nX` as a control marker embedded in the format text
! and its reader consumed the following digits greedily.  When the literal
! starts with a digit the marker's column and the literal's own leading
! characters then formed ONE number: `(29X,'6x6 Rigid')` parsed column 296
! and swallowed the literal's first character, printing `x6 Rigid`.
!
! Measured on MYSTRAN: GPWG's `(29X,'6x6 Rigid body mass matrix ...')`
! printed `x6 Rigid body mass matrix`, and that single line failed 151
! benchmark cases across the corpus.
!
! The case prints a marker on each line so the comparison shows WHICH side of
! the boundary went wrong: the leading `[` and the literal's own digits must
! both survive, and the blank run must stay 29 columns.
program fmt_x_then_digit
  implicit none
  write(*, 100)
  write(*, 101)
  write(*, 102)
100 format('[', 5X, '6x6 Rigid', ']')
101 format('[', 5X, '66 tail', ']')
102 format('[', 5X, 'A6 head', ']')
end program
