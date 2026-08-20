C gap_whole_array_zero_first_only.f
C Source: MYSTRAN/Source/EMG/EMG4/MITC_COVARIANT_BASIS.f90
C 生产周期: MITC_COVARIANT_BASIS  失败: DIFF (raasch_hook_k6rot_10.0.bdf, 21 diffs)
C Fortran:   通过 (编译并运行)
C deepf2c:   失败 (C++ 输出与 Fortran 不同 -> DIFF)
C
C 根因: 对 INTENT(OUT) 的 dummy 数组执行整体赋值 G(:,:) = ZERO 时，
C       deepf2c 只清零 flat 第一个元素:
C           for (f2c_integer _lv0 = 1; _lv0 <= 1; ++_lv0) { g(_lv0) = 0.0f; }
C       arr::operator()(int i) 是 1-based flat 访问，故 g(2,1)..g(3,3) 共 8 个
C       元素保留调用方旧值，随后累加 G(:,k) = G(:,k) + ... 时垃圾值被累入，
C       输出矩阵整体错误。MITC_COVARIANT_BASIS 中 G 由调用方未初始化传入，
C       栈垃圾导致 21 处数值 diff。
C 复现方式: 调用方先将 G 填为 1.0 (模拟脏内存)，子程序整体清零后累加。
C       Fortran 输出 8/12/10；deepf2c 生成的 C++ 输出 9/13/11。
      SUBROUTINE COVAR_LIKE(R, S, G)
      REAL, INTENT(IN) :: R, S
      REAL, INTENT(OUT) :: G(3,3)
      REAL :: PSH(4)
      REAL :: DPSHG(2,4)
      INTEGER :: GP
      PSH(1)=1.0
      PSH(2)=2.0
      PSH(3)=3.0
      PSH(4)=4.0
      DPSHG(1,1)=1.0
      DPSHG(1,2)=1.0
      DPSHG(1,3)=1.0
      DPSHG(1,4)=1.0
      DPSHG(2,1)=1.0
      DPSHG(2,2)=1.0
      DPSHG(2,3)=1.0
      DPSHG(2,4)=1.0
      G(:,:) = 0.0
      DO GP=1,4
         G(:,1) = G(:,1) + R * DPSHG(1,GP)
         G(:,2) = G(:,2) + S * DPSHG(2,GP)
         G(:,3) = G(:,3) + PSH(GP)
      ENDDO
      END SUBROUTINE COVAR_LIKE

      PROGRAM GAP_WHOLE_ARRAY_ZERO
      REAL G(3,3)
      G = 1.0
      CALL COVAR_LIKE(2.0, 3.0, G)
      PRINT *, G(1,1), G(2,1), G(3,1)
      PRINT *, G(1,2), G(2,2), G(3,2)
      PRINT *, G(1,3), G(2,3), G(3,3)
      END
