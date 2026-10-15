! A FORMAT literal's DOUBLED DELIMITER is folded for whichever quote
! character delimits the literal -- and only that one.
!
! The semantic authority is the character literal (F2018 7.4.4 / R724): a
! literal's value is its interior with each DOUBLED DELIMITER replaced by one
! delimiter character.  The delimiter is the quote character that OPENS the
! literal, so it alone doubles into an escape:
!
!   "(""A"")"     a "-delimited literal, interior (""A"")   -> value ("A")
!   '("A""B")'    a '-delimited literal, interior ("A""B")  -> value ("A""B")
!
! alforce's `_resolve_fmt` (src/lowering/io_hir.py) stripped the outer
! delimiter pair for BOTH quote characters but folded the doubling for ONE of
! them only -- `.replace("''", "'")` on the apostrophe branch, nothing on the
! double-quote branch.  A `"`-delimited FORMAT literal therefore kept both
! characters of its escaped delimiter, and the consumer of that value -- the
! runtime FORMAT parser, which sees the text as Fortran format syntax -- read
! the pair as an EMPTY quoted literal:
!
!     write(6, "(""A"")")     ! format value ("A")
!     gfortran:   A           alforce before the fix: an EMPTY line
!     emitted C++ before the fix: f2c::write(6, "(\"\"A\"\")", f2c::literal);
!                                  -> fortran_format_to_printf gives "%s"
!
! WHAT THIS FILE OBSERVES -- AND WHAT IT DOES NOT.
! The record IS the assertion: arms (1)-(3) write to unit 6 and the harness
! diffs this program's stdout against the gfortran reference byte for byte.
! Only arm (1) is red.  Arm (2) is the LATENT spelling a sibling measured: its
! `""` pair sits inside a `'`-delimited literal, where it is not an escape at
! all (the value keeps both characters and the runtime folds them later, when
! it scans the embedded `"..."`), so it printed A"B before the fix and still
! does after -- the honesty arm showing which spelling the defect never
! reached.  Arm (3) is the control: the `''` doubling the resolver already
! folded.  Arm (4) is the only arm asserted in-program, and it is the one that
! keeps the fix from over-reaching: it carries arm (2)'s `'`-delimited
! `("A""B",I1)` through an INTERNAL write, so it must still yield `A"B7` after
! the fold -- a fix that folded `""` wherever it saw it would break it.
!
! Arms (1)-(3) are NOT asserted in-program because a literal-only internal
! WRITE does not produce a record at all in this runtime today (the internal
! builder emits its trailing text only after a data item has been streamed),
! so an internal copy of arm (1) would be red for that separate reason.
!
! Reference output (gfortran, exit status 0):
!  A
!  A"B
!  it's
!  sq-literal+I1 [A"B7    ]
!  PASS
program gap_format_literal_doubled_dquote
  implicit none
  character(len=8) :: s
  integer :: nbad

  nbad = 0

  ! ── (1) RED: "-delimited FORMAT literal carrying its escaped delimiter ──
  write(6, "(""A"")")

  ! ── (2) the spelling the defect does not reach (see the header) ──
  write(6, '("A""B")')

  ! ── (3) CONTROL (folded today): '-delimited literal, '' doubling ──
  write(6, '("it''s")')

  ! ── (4) CONTROL + over-reach guard: arm (2)'s format, non-empty record ──
  s = '        '
  write(s, '("A""B",I1)') 7
  print *, 'sq-literal+I1 [', s, ']'
  if (s(1:3) /= 'A"B') nbad = nbad + 1
  if (s(4:4) /= '7') nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_format_literal_doubled_dquote
