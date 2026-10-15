! A literal-only INTERNAL WRITE must produce its literal text as the record.
!
! The semantic authority is the WRITE statement itself (F2018 12.11 /
! 12.6.2.2): an internal file's record IS the CHARACTER variable, and a
! formatted WRITE replaces that record with the formatted output — which,
! when the format carries no data-edit descriptor, is the format's own
! literal text.  The I/O list plays no part in that: `write(s,'("ab")')`
! is a legal statement with NO output items, and its record is "ab".
!
! alforce's internal-WRITE runtime builder (``sprintf_builder`` in
! src/runtime/write.h) assembles the record in an internal buffer and emits
! the format's trailing literal text — the text after the last data-edit
! descriptor, which for a literal-only format is the WHOLE text — in its
! destructor, from the ``trailing`` member.  But ``trailing`` is filled by
! ``parse_format()``, which was reached only from ``operator,`` — i.e. only
! when the statement HAS an output item.  With no items the format was never
! parsed, ``trailing`` stayed empty, and the destructor wrote an empty
! record:
!
!     character(len=6) :: s
!     s = '<none>'
!     write(s,'("ab")')
!       gfortran 15.2:  s == 'ab    '
!       alforce before the fix: s == '      '  (the record is empty)
!
! The same hole is reached through the substring form (the record is
! s(2:5) and the rest of s is left alone) and through any format whose text
! is entirely literal, whatever its length — hence the two RED arms below.
!
! THE CONTROL is arm (3): a format that also carries a data-edit descriptor
! WITH a matching output item.  ``operator,`` runs there, so the format IS
! parsed and the record lands today — "the statement has an internal file"
! alone cannot make these assertions fail.
!
! WHAT IS NOT ASSERTED.  Only records of statements that SUCCEED are read
! back.  A formatted output longer than the record is a separate condition
! (see tests/e2e_single/gap_internal_write_iostat.f90), and this runtime
! assigns a non-fitting record wholesale while gfortran applies it
! partially; that difference is deliberately out of scope here.
!
! Reference output (gfortran 15.2, exit status 0; the harness flags are
! -std=legacy -fcray-pointer -fallow-argument-mismatch -fallow-invalid-boz
! -fdec -finit-character=32 -finit-local-zero -w -fPIE -O3):
!  literal-only s=[ab    ]
!  substring    s=[<ab  >]
!  substr-item  s=[< 7  >]
!  with-item    s=[ab   7]
!  PASS
program gap_internal_write_literal_only
  implicit none
  character(len=6) :: s
  integer :: nbad

  nbad = 0

  ! ── (1) RED: the format's text is entirely literal, no I/O-list item ──
  s = '<none>'
  write(s,'("ab")')
  print *, 'literal-only s=[', s, ']'
  if (s /= 'ab    ') nbad = nbad + 1

  ! ── (2) RED: the same statement with a substring record — the record is
  !     s(2:5), so the characters outside the range must be left alone ──
  s = '<none>'
  write(s(2:5),'("ab")')
  print *, 'substring    s=[', s, ']'
  if (s /= '<ab  >') nbad = nbad + 1

  ! ── (3) CONTROL (bound today): a data-edit descriptor IS parsed in
  !     ``operator,``, both for a substring record and for a whole one ──
  s = '<none>'
  write(s(2:5),'(I2)') 7
  print *, 'substr-item  s=[', s, ']'
  if (s /= '< 7  >') nbad = nbad + 1

  s = '<none>'
  write(s,'("ab",I4)') 7
  print *, 'with-item    s=[', s, ']'
  if (s /= 'ab   7') nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_internal_write_literal_only
