! `MAX` 作用在 INTEGER 上不许变成 `f2c::max_double` —— 回归现场是列表输出印
! `7.0000000000000000` 而 gfortran 印 `7`。判据是印出来的值, 比读生成码更强。
      PROGRAM GAPMAX_I
      INTEGER I, J
      I = 3
      J = 7
      WRITE(*,*) MAX(I, J)
      END
