      PROGRAM MAIN
      INTEGER UNT, N, I, J, K
      REAL(8) V
      N = 15000000
      OPEN(10, FILE='d.dat', FORM='UNFORMATTED', STATUS='REPLACE')
      CALL WRITE_RECORDS(10, N)
      CLOSE(10)
      K = 0
      OPEN(10, FILE='d.dat', FORM='UNFORMATTED', STATUS='OLD')
      DO
         READ(10, END=100) I, J, V
         K = K + 1
         IF (K .EQ. 1) WRITE(*,*) 'rec1:', I, J, V
         IF (K .EQ. N) WRITE(*,*) 'recN:', I, J, V
      ENDDO
100   CONTINUE
      CLOSE(10)
      IF (K .EQ. N) THEN
         WRITE(*,*) 'verify OK, records =', K
      ELSE
         WRITE(*,*) 'verify FAILED, records =', K
      ENDIF
      END
