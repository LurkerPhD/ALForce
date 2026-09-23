C  排序键取自 NASTRAN-95 mis/xread.f:一个浮点字段编码成
C  SUM + SIGN*2000000000,量级逼近 +/-2147000000。
C  两者相减溢出:2147000000 - (-2147000000) 回绕为 -967296(负),
C  所以算术 IF 走负分支 —— 与 gfortran 一致。
      PROGRAM P
      INTEGER Y(2), R
      Y(1) = 2147000000
      Y(2) = -2147000000
      R = 0
      CALL SORTCMP(Y, R)
      WRITE (*, 910) R
  910 FORMAT ('RESULT=', I12)
      END
