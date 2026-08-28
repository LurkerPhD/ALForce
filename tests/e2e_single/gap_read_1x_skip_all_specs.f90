PROGRAM gap_read_1x_skip_all_specs
! X-editing in a READ format must skip record characters only ONCE, before
! the first data spec that follows it.  (1X,2A1) on the record " CC" must
! yield A(0)='C', A(1)='C' — the leading blank is skipped, then both C's are
! read.  A buggy read side applied the 1X skip before EVERY A1 spec instead
! (offsetting every read by one character and padding the tail with blanks).
!
! Regression source: MYSTRAN UTIL/READ_L1A reads the LINK-completion flag
! line with READ(L1A,103) (COMM(I),I=0,49), 103 FORMAT(1X,50A1).  With the
! bug, COMM(1) lost its 'C' flag and LINK2 aborted with
! "*ERROR 9998: COMM 1 INDICATES UNSUCCESSFUL LINK 1 COMPLETION."
  CHARACTER(1) :: A(0:1)
  INTEGER :: IOCHK
  A = '0'
  OPEN(UNIT=10, FILE='gap_tmp.txt', STATUS='REPLACE', ACTION='READWRITE')
  WRITE(10,103) 'C', 'C'
  REWIND(10)
  A = '0'
  READ(10,103, IOSTAT=IOCHK) A(0), A(1)
  CLOSE(10, STATUS='DELETE')
  IF (IOCHK /= 0) THEN
     WRITE(*,*) 'READ ERROR IOSTAT=', IOCHK
  ELSE IF (A(0) == 'C' .AND. A(1) == 'C') THEN
     WRITE(*,*) 'PASS: A(0),A(1) = CC'
  ELSE
     WRITE(*,*) 'FAIL: A(0),A(1) = ', A(0), A(1)
  ENDIF
103 FORMAT(1X,2A1)
END PROGRAM
