! 泛型 `SQRT` 对复数实参必须走复数开方 (`f2c::csqrt`), 不是 std::sqrt.
!
! 语料事实: eddQ 的 benchmark 挂起 (`ced`/`csep` 不终止).  chseqr 在同一 2x2
! 复数矩阵上参考 info=0, alforce info=2 (clahqr 迭代超限); 插桩显示
! `u=(-nan,0)` 来自 clahqr.f:408 的 `U = SQRT(H(I-1,I))*SQRT(H(I,I-1))`.
!
! 根因: SQRT 被无条件映射到 std::sqrt, 而 `f2c_c8` 是 `struct { r, i; }`
! (**不是 std::complex**), 于是 std::sqrt 匹配算术重载、逐分量开方:
!   std::sqrt(-1,1) 给 (nan, ...)    应为 (0.455090, 1.098684)
! 运行期早有正确的 `f2c::csqrt`(CSQRT 早映射到它), 但语料用的是**泛型 SQRT**.
!
! 判据是**值**: 与 gfortran 逐字对拍. 打印取 6 位小数 —— `f2c::csqrt` 走
! std::sqrt(std::complex<float>) (libstdc++ 内部经 hypot/double 再舍入回
! float), gfortran 全程 float, 末位可差 1 ULP (实测参考 0.4550898 /
! 生成 0.4550899); 逐位相等不是本测试的诉求. 缺陷在 6 位小数下分得很开
! (逐分量开方给 1.414214 / nan).
!
! 发射形态那半边 (`f2c::csqrt(z)` vs `std::sqrt(4.0)`) 由
! tests/codegen_check/complex_sqrt_takes_the_complex_helper.f 承载.
      PROGRAM SQRTDISP
      IMPLICIT NONE
      COMPLEX Z, W, U
      REAL R
      COMPLEX H(2,2)
      Z = (-1.0, 1.0)
      W = SQRT(Z)
      R = SQRT(4.0)
      H(1,2) = (2.0, 1.0)
      H(2,1) = (-1.0, 0.5)
      CALL CSQ(H, U)
      PRINT '(A,2F14.6)', 'C', W
      PRINT '(A,F14.6)', 'R', R
      PRINT '(A,2F14.6)', 'U', U
      END

      SUBROUTINE CSQ(H, U)
      COMPLEX H(2,2), U
      U = SQRT(H(1,2))*SQRT(H(2,1))
      END
