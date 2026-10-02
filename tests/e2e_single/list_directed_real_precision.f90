! 列表制导 REAL 输出的精度必须与 gfortran 一致。
!
! 逐 case: r4/r8 各取指数形式、定点形式、零、负零。零与负零是最容易被"格式化
! 成定点"的实现弄错的一对(gfortran 都印 0.00000000, 但符号位不同 -> 负零要
! 带负号)。
!
! 夹具由 CASES 展开成语句, 与原测试逐字相同。
PROGRAM GAPLDPREC
  REAL :: R
  DOUBLE PRECISION :: D
  R = 1.0E-3; PRINT *, 'r4 e1', R
  R = 1.0E-5; PRINT *, 'r4 e2', R
  R = 123456.0; PRINT *, 'r4 f1', R
  R = 0.0; PRINT *, 'r4 z', R
  R = -0.0; PRINT *, 'r4 nz', R
  D = 1.0D-3; PRINT *, 'r8 e1', D
  D = 0.0D0; PRINT *, 'r8 z', D
  D = -0.0D0; PRINT *, 'r8 nz', D
END
