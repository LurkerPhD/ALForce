! REAL(r4) 的 MAX 不许被窄化成整型 helper。
      PROGRAM GAPMAX_R
      REAL X, Y
      X = 3.0
      Y = 7.0
      WRITE(*,*) MAX(X, Y)
      END
