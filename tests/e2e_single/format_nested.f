      PROGRAM MAIN
      INTEGER J
      J = 42
      WRITE(*, 100) J
      DO 10 I = 1, 1
      WRITE(*, 200) I
  200 FORMAT(I5)
   10 CONTINUE
  100 FORMAT(I5)
      END
