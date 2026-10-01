C CODEGEN_CHECK
C 假定大小哑元的标量下标必须写成 Fortran 形态 z(i, j), 不是展平的 z[...]。
C
C 同一份夹具 (Z(LDZ,*)) 此前渲染成
C
C     z[((i-1))*((1)*(ldz))+((1-1))]        // Z(I,1)
C
C 算术上是对的(rank-2 的 * 只进 capacity, 不进步长), 但读的人要心算一遍列主序
C 偏移才能认出这是 Z(I,1)。operator() 的 _lb 就是同一个符号的 lower bound
C (abi.calling._arr_view_deref 与 _param_subscript_info 读的是同一个
C CppArrayType.lower_bounds), 所以 (idx - _lb) 与展平式逐位相同 ——
C tests/e2e_single/assumed_size_scalar_subscripts_agree.f 把值钉住。
C
C 作者 2026-09-29 的契约: 转译出的业务码**不得出现任何显式 operator[]**,
C 扁平下标的计算只允许在 runtime 里做。所以两个分支(哑元与常量界局部量)
C 都钉 (), 断言无条件禁止 z[ —— 谁把扁平形态改回来都会红。
C
C 本文件同时承担原 test_numeric_assumed_size_dummy_still_keeps_fortran_form
C 的对照组职责: 数值假定大小哑元必须走 (), 与字符元素数组(另一个文件)
C 分开。
C CHECK: HAS z(i, 1)
C CHECK: HAS z(i, 2)
C CHECK: NOT z[
      PROGRAM W
      INTEGER :: I, J
      REAL    :: Z(6, 4)
      DO J = 1, 4
         DO I = 1, 6
            Z(I, J) = -1.0
         END DO
      END DO
      CALL FILLZ( Z, 6, 3 )
      WRITE(*,'(24F6.1)') ((Z(I,J), I = 1, 6), J = 1, 4)
      END PROGRAM W

      SUBROUTINE FILLZ( Z, LDZ, N )
      INTEGER :: LDZ, N
      REAL    :: Z(LDZ, *)
      INTEGER :: I
      DO I = 1, N
         Z(I, 1) = REAL(I)
         Z(I, 2) = -REAL(I)
      END DO
      END SUBROUTINE FILLZ
