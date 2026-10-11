C CODEGEN_CHECK
C CHECK: HAS f2c::csqrt(z)
C CHECK: HAS f2c::csqrt(h(1, 2))
C CHECK: HAS std::sqrt(4.0
C
C 泛型 `SQRT` 的支配排名必须按**类型**定, 不是按名字序.
C
C `SQRT(复数)` -> `f2c::csqrt`; `SQRT(实数)` 仍是 `std::sqrt` (反向红线:
C 一起改成 csqrt 也错). 判据是发射的 helper 名 —— 编译和运行都区分不出
C 一个"碰巧对"的名字序, 只有文本能.
C
C 值那一半 (复数根而非逐分量开方的 NaN) 由
C tests/e2e_single/complex_sqrt_dispatch.f 运行对拍.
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
