! ERR= on an INTERNAL WRITE must transfer control to its label when the
! statement meets an ERROR CONDITION.
!
! The semantic authority is the WRITE statement's own control list: F2018
! R1213 makes ERR= an io-control-spec of the write-stmt, and 12.11.5
! requires the statement to transfer control to the labelled statement when
! an ERROR CONDITION occurs.  12.6.2.3 makes an edit descriptor
! TYPE-SPECIFIC — an integer edit descriptor (Iw/Bw/Ow/Zw) applies to an
! INTEGER data item and a real one (Fw.d/Ew.d/Gw.d) to a REAL item — so a
! data item of an incompatible type is such a condition.
!
! alforce's emitter built the internal-WRITE chain and stopped there:
! ``_emit_internal_write`` (src/cpp_ir/emitter.py) ignored ``err_label``
! altogether, so no branch was emitted and the label was unreachable.  The
! runtime could not have reported a condition either: its internal-WRITE
! builder had no error channel at all (only the IOSTAT= code, whose
! non-zero value is the record overflow — an end-of-record condition).
!
! WHICH condition can be asserted is decided by measurement, not by the
! standard alone: the two reference processors file the conditions of an
! internal WRITE DIFFERENTLY (all measured on this project's harness flags).
!
!     write(s,'(I3)',err=100) 'abc'          ! CHARACTER under a numeric
!       gfortran 15.2: transfer, IOSTAT 5006      edit descriptor
!       ifort    2021.4: transfer, IOSTAT 61      -> BOTH, so arm (1) is
!                                                  asserted
!     write(s,'(I3)',err=100) 1.5d0, and an INTEGER under Fw.d
!       gfortran 15.2: transfer, IOSTAT 5006
!       ifort    2021.4: NO transfer, IOSTAT 0 — it formats them ("***",
!                        "0.000")                 -> neither branch can be
!                                                  asserted for both
!     write(s3,'(I10)',iostat=ios,err=100) 12345   ! s3 of length 3
!       gfortran 15.2: NO transfer, ios = -2 (end-of-record)
!       ifort    2021.4: transfer,   ios = 66   -> arm (2) pins the
!                                                  processor's own answer
!
! So arm (1) asserts the transfer (both references take it), and arm (2)
! asserts only what both agree on — that the statement reported the overflow
! at all (``ios /= 0``), while the transfer it made and the code it reported
! are PRINTED and diffed against this configuration's own reference, exactly
! as tests/e2e_single/gap_internal_write_iostat.f90 does for the codes.
!
! THE CONTROLS are arms (3) and (4): a matching descriptor (no condition, so
! no transfer, and the record must still land) and ERR= on an internal READ
! (bound before this change).  Neither "the statement has an internal file"
! nor "the statement has an ERR= label" can make arm (1) fail by itself.
!
! WHAT IS NOT ASSERTED.  The record of a statement that met a condition is
! never printed: the references disagree about it (gfortran leaves the
! unwritten part alone, ifort blanks the record, this runtime assigns the
! record it built).  Nor is the IOSTAT= code of an incompatible item printed
! — it is processor-defined (5006 vs 61).
!
! Reference output (exit status 0):
!                       gfortran 15.2                 ifort 2021.4
!  char-under-I   hit=           1              hit=           1
!  overflow       hit=           0  ios=-2      hit=           1  ios= 66
!  match          hit=           0  ios= 0      identical
!  read-err       hit=           1              hit=           1
!  PASS
program gap_internal_write_err_label
  implicit none
  character(len=8) :: s
  character(len=3) :: s3
  character(len=4) :: u
  character(len=10) :: t
  integer :: ios, n, hit, nbad

  nbad = 0

  ! ── (1) RED: a CHARACTER data item under a numeric edit descriptor is an
  !     error condition in BOTH references, so the transfer is assertable ──
  hit = 0
  write(s,'(I3)',err=100) 'abc'
  goto 200
100 continue
  hit = 1
200 continue
  print *, 'char-under-I   hit=', hit
  if (hit /= 1) nbad = nbad + 1

  ! ── (2) RED under ifort: a formatted record longer than the internal file
  !     record.  The references disagree on whether ERR= catches it, so this
  !     arm prints what each of them does and asserts only that the overflow
  !     was reported ──
  s3 = 'abc'
  ios = 99
  hit = 0
  write(s3,'(I10)',iostat=ios,err=300) 12345
  goto 400
300 continue
  hit = 1
400 continue
  print *, 'overflow       hit=', hit, ' ios=', ios
  if (ios == 0) nbad = nbad + 1

  ! ── (3) CONTROL (bound today): a matching descriptor meets no condition,
  !     so the label is NOT reached and the record IS written ──
  t = '@@@@@@@@@@'
  ios = 99
  hit = 0
  write(t,'(I5)',iostat=ios,err=500) 42
  goto 600
500 continue
  hit = 1
600 continue
  print *, 'match          hit=', hit, ' ios=', ios, ' t=[', t, ']'
  if (hit /= 0) nbad = nbad + 1
  if (ios /= 0) nbad = nbad + 1
  if (t /= '   42     ') nbad = nbad + 1

  ! ── (4) CONTROL (bound today): ERR= on an internal READ ──
  u = 'abc'
  n = 0
  hit = 0
  read(u,'(I3)',err=700) n
  goto 800
700 continue
  hit = 1
800 continue
  print *, 'read-err       hit=', hit
  if (hit /= 1) nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_internal_write_err_label
