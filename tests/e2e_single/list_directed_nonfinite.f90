! 列表制导输出的 Inf 必须与 gfortran 逐字一致。
!
! r4/r8 各取 +Inf/-Inf。gfortran 印 `Infinity` / `-Infinity`; 交给 C 的
! printf("%g") 会印 `inf`, 拼写与大小写都不同。
!
! ⚠️ 只测 Infinity, 不测 NaN —— NaN 的列表制导拼写是**处理器相关**的, 实测:
!     gfortran : NaN
!     ifort    : 0.0000000E+00   (r4) / 0.000000000000000E+000 (r8)
! 没有跨编译器统一答案, 四配置对拍必然在 ifort 下红。两个值走的是 write.h 里
! **同一条** `std::isnan(val) || std::isinf(val)` 分支, 所以 Infinity 已经覆盖
! 了那条路径; 单独钉 NaN 的拼写属另一个判据面(见仓库里 runtime 类探针)。
PROGRAM GAPLDINF
  REAL :: R, O
  DOUBLE PRECISION :: D, OD
  O = 1.0
  OD = 1.0D0
  R = O/0.0
  D = OD/0.0D0
  PRINT *, 'r4 inf', R
  PRINT *, 'r4 -inf', -R
  PRINT *, 'r8 inf', D
  PRINT *, 'r8 -inf', -D
END
