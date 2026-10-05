! gap_hoist_collide_slice_accum.f90
!
! Source: MYSTRAN/Source/EMG/EMG4/MITC_COVARIANT_BASIS.f90
! 生产周期: MITC_COVARIANT_BASIS  失败: DIFF (raasch_hook_k6rot_10.0.bdf, 3994 diffs)
! Fortran:   通过 (编译并运行)
! alforce:   失败 (C++ 运行输出与 Fortran 不同 -> DIFF)
!
! 根因: DO 循环内相邻的两条 slice 自累加语句各走一遍 fused scalar loop
!       lowering（stmt_hir.py 的 loop-invariant scalar hoist，commit c9c3aaae），
!       每条语句把 loop-invariant 的标量数组读提升成同名 pre-loop const
!       （__inv0/__inv1）。第二条语句（G(:,2)）的提升声明与第一条（G(:,1)）
!       重名而被丢弃，其引用解析到第一条的 const:
!
!       Fortran:  G(:,2) = G(:,2) + XEL(GP,:)*DPSHG(2,GP) + DIRECTOR(:,GP)*...*DPSHG(2,GP)*...
!       生成的 C++: g(_lv0,2) = g(_lv0,2) + xel[...]*__inv0 + director[...]*__inv1
!                   其中 __inv0 == __inv1 == dpshg(1, gp)  （应为 dpshg(2, gp)）
!
!       => 协变基向量的第二列 g_s 用 dN/dr 行算出 -> Jacobian 第 2 列错 ->
!          K6ROT 刚度错误 -> deck raasch_hook_k6rot_10.0.bdf 3994 处数值 DIFF。
!
! 复现方式: DPSHG 第 1 行 = 1..4、第 2 行 = 10..40（相差 10 倍），错配立即
!       放大为 10 倍差。REF 在主程序里用纯标量展开复算同一公式（无 slice
!       语句，不会被 lowering 改写）。Fortran 输出 PASS；生成的 C++ 输出
!       FAIL（G(1,2)=1340 vs REF=13400）。
!
! 既有案例 gap_whole_array_zero_first_only.f 也提取自本 stem（覆盖 G(:,:)=ZERO
!       只清零首元素 bug），但其 DPSHG 两行全为 1.0，恰好掩盖此行列错配；
!       本案例用两行不同值作判别轴。
      MODULE M_STUF
      REAL :: XEL(4,3)
      REAL :: DIRECTOR(3,4)
      REAL :: THK(4)
      END MODULE M_STUF

      SUBROUTINE COV(T, DPSHG, PSH, G)
      USE M_STUF
      INTEGER :: GP
      REAL, INTENT(IN) :: T
      REAL, INTENT(IN) :: DPSHG(2,4)
      REAL, INTENT(IN) :: PSH(4)
      REAL, INTENT(OUT) :: G(3,3)
      G(:,:) = 0.0
      DO GP=1,4
         G(:,1) = G(:,1) + XEL(GP,:) * DPSHG(1,GP) + DIRECTOR(:,GP) * (T/2.0) * DPSHG(1,GP) * THK(GP)
         G(:,2) = G(:,2) + XEL(GP,:) * DPSHG(2,GP) + DIRECTOR(:,GP) * (T/2.0) * DPSHG(2,GP) * THK(GP)
         G(:,3) = G(:,3) + DIRECTOR(:,GP) * THK(GP) / 2.0 * PSH(GP)
      ENDDO
      END SUBROUTINE COV

      PROGRAM GAP_HOIST_COLLIDE
      USE M_STUF
      REAL :: DPSHG(2,4), PSH(4), G(3,3), REF(3,3)
      INTEGER :: GP, I
      REAL :: T
      T = 2.0
      XEL = 0.0
      DO GP = 1, 4
         DO I = 1, 3
            XEL(GP,I) = GP * 10.0 + I
         ENDDO
      ENDDO
      DIRECTOR = 0.0
      DO GP = 1, 4
         DO I = 1, 3
            DIRECTOR(I,GP) = I * 100.0 + GP
         ENDDO
      ENDDO
      THK = 0.0
      DO GP = 1, 4
         THK(GP) = 1.0
      ENDDO
      DO GP = 1, 4
         DPSHG(1,GP) = GP
         DPSHG(2,GP) = GP * 10.0
         PSH(GP) = 1.0
      ENDDO
      CALL COV(T, DPSHG, PSH, G)
      REF = 0.0
      DO GP = 1, 4
         DO I = 1, 3
            REF(I,1) = REF(I,1) + XEL(GP,I) * DPSHG(1,GP) + DIRECTOR(I,GP) * (T/2.0) * DPSHG(1,GP) * THK(GP)
            REF(I,2) = REF(I,2) + XEL(GP,I) * DPSHG(2,GP) + DIRECTOR(I,GP) * (T/2.0) * DPSHG(2,GP) * THK(GP)
            REF(I,3) = REF(I,3) + DIRECTOR(I,GP) * THK(GP) / 2.0 * PSH(GP)
         ENDDO
      ENDDO
      IF (ALL(ABS(G - REF) < 1.0E-4)) THEN
         PRINT *, 'PASS: covariant basis matches scalar reference'
      ELSE
         PRINT *, 'FAIL row 1:', G(1,1), G(1,2), G(1,3), 'ref:', REF(1,1), REF(1,2), REF(1,3)
      ENDIF
      END PROGRAM GAP_HOIST_COLLIDE
