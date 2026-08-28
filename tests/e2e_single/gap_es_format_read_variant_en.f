! gap_es_format_read_variant_en — discriminating variant for the ES-format
! READ fix: the EN edit descriptor (ENw.d, engineering notation) carries the
! same S/N scientific-prefix between the letter and the field width as ES.
! A proxy fix that textually replaces "ES"->"E" (or only skips the 'S'
! prefix) passes gap_es_format_read.f but must FAIL here, because the 'N'
! prefix must also be skipped before scanning the width.
!
! Root cause (same as gap_es_format_read.f): fortran_format_to_scanf()
! parsed "1EN14.6" as E editing and scanned the field width right after
! 'E', hitting 'N' -> w=0 -> default 12 instead of the true 14, truncating
! the 14-wide field and failing strtod (IOSTAT=5005).
!
! Fortran: PASS (IOSTAT=0, X=2.0, GAP_TEST_PASS)
      PROGRAM GAP_ES_FORMAT_READ_VARIANT_EN
      IMPLICIT NONE
      INTEGER :: IOS
      REAL(8) :: X
      OPEN(UNIT=10, FILE='/tmp/gap_es_format_read_variant_en.dat',
     1     STATUS='REPLACE', IOSTAT=IOS)
      IF (IOS /= 0) THEN
         WRITE(*,*) 'OPEN WRITE FAIL', IOS
         STOP
      ENDIF
      WRITE(10,193) 2.0D0
      CLOSE(10)
      OPEN(UNIT=10, FILE='/tmp/gap_es_format_read_variant_en.dat',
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
 193  FORMAT(1X,1EN14.6)
      END PROGRAM
