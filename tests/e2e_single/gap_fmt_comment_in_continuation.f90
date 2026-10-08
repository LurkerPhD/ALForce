! gap_fmt_comment_in_continuation — a whole-line comment INSIDE a continued
! statement must be skipped without breaking the logical line.
!
! A comment carries no tokens, so it neither continues a logical line nor
! ends one: the `&` on the line before it is still pending, and the line
! after it still completes the statement.  The free-format lexer used to
! fall through such a line to the inline-comment stripper, which cleaned it
! to the empty string — and the "no trailing &" arm then appended that empty
! string and FLUSHED, emitting the statement assembled so far:
!
!     IF((A) .OR. (B) .OR.                &
!        ! (E) .OR.                       <- legal Fortran, ignored
!        (WN)) THEN
!
! became `IF((A) .OR. (B) .OR.` — "Expected DELIMITER".  MYSTRAN writes
! exactly this shape (`Source/LK9/LINK9/LINK9.f90`), so the defect cost that
! corpus a translation unit.
!
! The condition here is false either way: the commented-out `(E)` is NOT
! part of it, so the false branch must be taken.  A truncation would not
! compile at all; an over-eager join that kept `(E)` would print TAKEN.
program gap_fmt_comment_in_continuation
  implicit none
  logical :: a, b, c, d2, e, wn
  a = .false.
  b = .false.
  c = .false.
  d2 = .false.
  e = .true.
  wn = .false.
  if ((a) .or. (b) .or. (c) .or. (d2) .or.               &
     ! (e) .or.
     (wn)) then
    print *, 'BRANCH-TAKEN'
  else
    print *, 'BRANCH-NOT-TAKEN'
  end if
end program
