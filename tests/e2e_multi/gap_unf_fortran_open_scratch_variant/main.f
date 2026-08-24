      PROGRAM MAIN
      INTEGER UNT, I, J, K
      REAL(8) V
      UNT = 10
      OPEN(UNT, STATUS='SCRATCH', FORM='UNFORMATTED',
     &     ACTION='READWRITE')
      DO K = 1, 2
         WRITE(UNT) K, K * 2, DBLE(K) * 1.5D0
      ENDDO
      REWIND(UNT)
      CALL CHECK_FORM(UNT)
      CLOSE(UNT)
      END
