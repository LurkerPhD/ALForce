      PROGRAM P
C     A brace-section that carries a CHAIN of scalar operations must
C     lower to the same form a single operation does:
C         G({1,3},2) * s / t
C     MYSTRAN does exactly this in EMG4/MITC4_COVARIANT_STRAIN_DIRECT_
C     INTERPOLATION and EMG4/MITC8_B:
C         V1(1:3,GP) = X_R - DIRECTOR(1:3,GP)*DOT_PRODUCT(..)/DOT_PRODUCT(..)
C         G_COL(:)   = G(:,I) - G(:,J)*G_RS/G_JJ
C     Both operands of the inner ``*`` and the outer ``/`` are scalars, so
C     the whole right-hand side is one section plus a chain of scalar ops.
      DOUBLE PRECISION G(3,3), OUT(3), DIV, MUL
      INTEGER I, J
      DIV = 2.0D0
      MUL = 3.0D0
      DO J = 1, 3
         DO I = 1, 3
            G(I,J) = DBLE(I) + 10.0D0*DBLE(J)
         ENDDO
      ENDDO
C     (a) section * scalar / scalar  -- the MITC4 covariant form
      OUT(:) = G(:,2) * MUL / DIV
      WRITE (*,'(3F8.2)') (OUT(I), I = 1, 3)
C     (b) section - section * scalar / scalar  -- the MITC8_B form
      OUT(:) = G(:,3) - G(:,2) * 4.0D0 / DIV
      WRITE (*,'(3F8.2)') (OUT(I), I = 1, 3)
C     (c) chained on a column of a rank-2 destination
      OUT(:) = G(:,1) * MUL / DIV * DIV
      WRITE (*,'(3F8.2)') (OUT(I), I = 1, 3)
      END
