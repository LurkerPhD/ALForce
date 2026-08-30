C gap_matmul_vec_mat_row_variant.f
C 判别变体: b 的每行每列都是非平凡不同值 (GDA(I,J) = I + 10*J),
C 任何 b 元素映射错位 (如只对第一列侥幸的修补) 都会导致 DIFF。
C 预期 T(J) = SUM_I PSH(I)*GDA(I,J) = 14 + 60*J -> 74, 134, 194, 254
      PROGRAM GAP_MATMUL_VEC_MAT_ROW_VARIANT
      IMPLICIT NONE
      INTEGER I, J
      REAL*8 PSH(3), GDA(3,4), T(4)
      DO I = 1, 3
         PSH(I) = DBLE(I)
      ENDDO
      DO J = 1, 4
         DO I = 1, 3
            GDA(I,J) = DBLE(I + 10*J)
         ENDDO
      ENDDO
      T = MATMUL(PSH, GDA)
      PRINT *, 'T =', T
      END
