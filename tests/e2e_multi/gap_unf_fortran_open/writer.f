      SUBROUTINE WRITE_RECORDS(UNT, N)
      INTEGER UNT, N, I, J
      REAL(8) V
      DO I = 1, N
         J = I * 2
         V = DBLE(I) * 1.5D0
         WRITE(UNT) I, J, V
      ENDDO
      CLOSE(UNT)
      END
