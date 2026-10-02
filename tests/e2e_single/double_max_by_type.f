! DOUBLE PRECISION 的 MAX 仍须用双精度 helper。
      PROGRAM GAPMAX_D
      DOUBLE PRECISION X, Y
      X = 3.0D0
      Y = 7.0D0
      WRITE(*,*) MAX(X, Y)
      END
