! IOSTAT= on an INTERNAL WRITE must be BOUND and SET.
!
! The semantic authority is the I/O statement's own control list: F2018
! R1213 lists `IOSTAT = scalar-int-variable` as an io-control-spec of BOTH
! the read-stmt and the write-stmt, and 12.11.4 requires the statement to
! define that variable -- 0 when no error condition occurred, otherwise the
! processor's code for the condition that did.  An internal file's record is
! the CHARACTER variable (or the substring) itself, so a WRITE whose
! formatted output does not fit that record is an error condition and the
! excess is discarded (F2018 12.6.2.2).
!
! alforce's emitter built the internal-WRITE chain WITHOUT the statement's
! IOSTAT variable -- `_emit_internal_write` (src/cpp_ir/emitter.py) never
! appended `.iostat(...)`, while `_emit_internal_read` did -- so the target
! kept whatever value it had before the statement:
!
!     write(s, '(I10)', iostat=ios) 12345    ! s len 3   (too short)
!     write(s, *,       iostat=ios) 12345    ! s len 3   (too short)
!     write(t, '(I10)', iostat=ios) 12       ! t len 20  (fits)
!       gfortran 15.2:        ios = -2, -2, 0
!       ifort    2021.4:      ios = 66, 66, 0
!       alforce before the fix: ios = 99 (untouched) in all three
!
! THE ERROR CODE IS PROCESSOR-DEFINED, and the two processors DISAGREE, both
! measured for these exact statements (gfortran 15.2 and the harness's ifort
! config): gfortran reports its end-of-record code (-2, the value
! ISO_FORTRAN_ENV calls IOSTAT_EOR), ifort reports 66. The runtime assigns
! gfortran's by its name and ifort's by the literal, in one
! compiler-conditional rule (see `internal_write_iostat` in
! src/runtime/write.h, which also carries the measurements).
!
! WHAT IS ASSERTED WHERE.  In-program each arm asserts only what is
! processor-INDEPENDENT -- the too-short arms that an error condition was
! reported at all (`ios == 0` would mean the statement looked successful),
! the fitting arm that it was not -- while the printed `ios` prints the
! exact code and the harness diffs it byte for byte against THIS config's
! reference.  So the code itself is pinned by the record, not by a literal
! in the test: asserting `ios == -2` here would bake gfortran's
! processor-defined value into a test the ifort config also runs.
!
! WHAT THIS FILE DOES NOT OBSERVE.  Only the record of a WRITE that FITS is
! printed, never the record of a too-short one.  gfortran applies a
! too-short internal record PARTIALLY (it writes the fields that fit and
! leaves the rest of the record alone: `write(s,'(I3,I3)',...) 12, 34` with s
! len 3 leaves ` 12`), while this runtime assigns the formatted record into
! the target wholesale.  That record-CONTENT difference is a separate defect
! and is deliberately not asserted here: printing `s` on the too-short arms
! would pin gfortran's partial-application rule, not the dropped IOSTAT this
! test is about.
!
! The control is arm (4): `IOSTAT` on an internal READ, which the emitter
! already bound, so "the variable is an internal-I/O status" alone cannot
! make these tests red.
!
! Reference output (gfortran, exit status 0; ifort differs only in the two
! too-short codes, 66 instead of -2):
!  too-short-formatted  ios =          -2
!  too-short-list       ios =          -2
!  fits-formatted       ios =           0  t=[        12          ]
!  read-fits            ios =           0  n =          12
!  PASS
program gap_internal_write_iostat
  implicit none
  character(len=3)  :: s
  character(len=3)  :: u
  character(len=20) :: t
  integer :: ios, n, nbad

  nbad = 0

  ! ── (1) RED: the record (len 3) is too short for the output list (I10) ──
  s = 'ABC'
  ios = 99
  write(s, '(I10)', iostat=ios) 12345
  print *, 'too-short-formatted  ios =', ios
  if (ios == 0) nbad = nbad + 1

  ! ── (2) RED: same for a list-directed output whose field does not fit ──
  s = 'ABC'
  ios = 99
  write(s, *, iostat=ios) 12345
  print *, 'too-short-list       ios =', ios
  if (ios == 0) nbad = nbad + 1

  ! ── (3) RED: the record IS long enough -> 0, and the value lands ──
  t = '@@@@@@@@@@@@@@@@@@@@'
  ios = 99
  write(t, '(I10)', iostat=ios) 12
  print *, 'fits-formatted       ios =', ios, ' t=[', t, ']'
  if (ios /= 0) nbad = nbad + 1
  if (t /= '        12          ') nbad = nbad + 1

  ! ── (4) CONTROL (bound today): IOSTAT on an internal READ ──
  u = ' 12'
  n = 0
  ios = 99
  read(u, '(I3)', iostat=ios) n
  print *, 'read-fits            ios =', ios, ' n =', n
  if (ios /= 0) nbad = nbad + 1
  if (n /= 12) nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_internal_write_iostat
