      PROGRAM GAP_MATVEC
      IMPLICIT NONE
      INTEGER I, J
      REAL*8 X(3), T(3,3), V(3), R(3)
      REAL*8 M(4,3)
      V(1) = 1.0D0
      V(2) = 2.0D0
      V(3) = 3.0D0
      DO J = 1, 3
        DO I = 1, 4
          M(I,J) = 0.0D0
        ENDDO
      ENDDO
      M(1,1) = 1.0D0
      M(2,2) = 1.0D0
      M(3,3) = 1.0D0
      DO I = 1, 4
        X(:) = 0.0D0
      ENDDO
      DO I = 1, 3
        X(:) = X(:) + M(I,:) * 2.0D0
      ENDDO
      T = 0.0D0
      T(1,1) = 1.0D0
      T(2,2) = 1.0D0
      T(3,3) = 1.0D0
      R = MATMUL(T, V)
      PRINT *, 'X =', X
      PRINT *, 'R =', R
      END
