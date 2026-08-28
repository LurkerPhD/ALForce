! gap_es_format_read — READ with an ES edit descriptor (1X,1ES14.6) fails
! with IOSTAT=5005.
!
! Source: benchmarks/MYSTRAN/Source/UTIL/READ_L1A.f90 (FORMAT 193 reads
!   PARAM CBMIN3/CBMIN4 from file LINK1A).
! Prod cycle: UTIL/READ_L1A  Failure: DIFF (103_one_subcase.bdf, 21 diffs)
!   baseline (Fortran): LINK 2 reads CBMIN3/CBMIN4 OK, full analysis runs
!   current (C++):      *ERROR 906: IOSTAT=5005 reading record 13/14 for
!                       "PARAMS THAT NEED TO STAY SAME IN A RESTART",
!                       PROCESSING TERMINATED — F06 truncated at LINK 2 BEGIN
!
! Root cause: fortran_format_to_scanf() parses "1ES14.6" as repeat=1 with
!   E editing, then scans the field width right after 'E' — but ESw.d
!   carries the 'S' scientific-mode prefix, so the width scan sees 'S',
!   yields w=0 and defaults to 12 instead of the true 14.  The 14-wide
!   field "  2.000000E+00" is truncated to "  2.000000E+", strtod fails,
!   read_error is set, and the destructor assigns IOSTAT=5005.
!   (Plain E14.6 reads fine — only the S variant is broken.)
!
! Fortran: PASS (IOSTAT=0, X=2.0, GAP_TEST_PASS)
! deepf2c: FAIL (IOSTAT=5005, X unchanged -> GAP_TEST_FAIL)
      PROGRAM GAP_ES_FORMAT_READ
      IMPLICIT NONE
      INTEGER :: IOS
      REAL(8) :: X
      OPEN(UNIT=10, FILE='/tmp/gap_es_format_read.dat',
     1     STATUS='REPLACE', IOSTAT=IOS)
      IF (IOS /= 0) THEN
         WRITE(*,*) 'OPEN WRITE FAIL', IOS
         STOP
      ENDIF
      WRITE(10,193) 2.0D0
      CLOSE(10)
      OPEN(UNIT=10, FILE='/tmp/gap_es_format_read.dat',
     1     STATUS='OLD', IOSTAT=IOS)
      IF (IOS /= 0) THEN
         WRITE(*,*) 'OPEN READ FAIL', IOS
         STOP
      ENDIF
      X = -1.0D0
      READ(10,193,IOSTAT=IOS) X
      WRITE(*,*) 'IOSTAT=', IOS, ' X=', X
      IF (IOS == 0 .AND. ABS(X - 2.0D0) < 1.0D-12) THEN
         WRITE(*,*) 'GAP_TEST_PASS'
      ELSE
         WRITE(*,*) 'GAP_TEST_FAIL'
      ENDIF
      CLOSE(10, STATUS='DELETE')
 193  FORMAT(1X,1ES14.6)
      END PROGRAM
