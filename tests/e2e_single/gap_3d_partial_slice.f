      PROGRAM GAP_3D_PARTIAL_SLICE
      IMPLICIT NONE
      INTEGER I, J, K
      REAL*8 B(2,3), B1(2,3,4), H(4)
      DO K = 1, 4
        DO J = 1, 3
          DO I = 1, 2
            B1(I,J,K) = I + J*10 + K*100
          ENDDO
        ENDDO
      ENDDO
      B = 0.0D0
      H(1) = 1.0D0
      H(2) = 2.0D0
      H(3) = 3.0D0
      H(4) = 4.0D0
      DO K = 1, 4
        B = B + B1(:,:,K) * H(K)
      ENDDO
      PRINT *, 'B =', B
      END
