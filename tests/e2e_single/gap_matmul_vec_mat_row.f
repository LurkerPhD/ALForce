C gap_matmul_vec_mat_row.f
C 来源: benchmarks/MYSTRAN/Source/EMG/EMG5/HEXA.f90 (stem EMG5/HEXA.f90)
C 生产循环: EMG5/HEXA.f90   失败: DIFF (Benchmark/SB-HEXA08-02-02-020-CANT-AR1-RED-2x2x2, 21 diffs)
C 根因: f2c::matmul(arr<T,1>, arr<T,2>) (Fortran MATMUL(vector, matrix)
C       行向量 x 矩阵) 实现错误: 对 b 的转置重映射 bmt(k,i)=data[k+i*m]
C       按列主序读法取错元素 (应为 data[i+k*n]), 导致结果元素取自
C       错误行列。HEXA.f90 的 TGAUSS(1,:) = MATMUL(PSH, GRID_DT_ARRAY)
C       走此路径, PTE 热载向量错误 -> 温度 subcase 位移/应力全错,
C       而重力 subcase (只走 2D*2D / 2D*1D matmul) 完全正常。
C Fortran:   PASS (正确输出 T = 5 0 0 0 0)
C deepf2c:   FAIL (生成的 f2c::matmul(1D,2D) 输出 1.25 1.25 1.25 0.625 0.625 -> DIFF)
      PROGRAM GAP_MATMUL_VEC_MAT_ROW
      IMPLICIT NONE
      INTEGER I, J
      REAL*8 PSH(8), GDA(8,5), T(5)
      DO I = 1, 8
         PSH(I) = 0.125D0
      ENDDO
      DO J = 1, 5
         DO I = 1, 8
            GDA(I,J) = 0.0D0
         ENDDO
      ENDDO
      DO I = 1, 8
         GDA(I,1) = 5.0D0
      ENDDO
      T = MATMUL(PSH, GDA)
      PRINT *, 'T =', T
      END
