! gap_col_slice_expr_other_col — col slice RHS references another col of
! the SAME array:  G(:,I) = G(:,I) - G(:,J)*S  (J != I)
!
! Source pattern: MYSTRAN MITC8_B / MITC4 (g.col(i) = g.slice(i) - ...)
! Lowering previously emitted a materializing slice expression
! (g.col(i) = g.slice(..) - g.slice(..)*s); the fused elementwise loop is
! the correct lowering (each element reads old g once).  Guard against
! regression to the materializing form / wrong value.
      MODULE M_GAP
      REAL :: G(3,3)
      END MODULE M_GAP

      SUBROUTINE COLEXPR(S, J)
      USE M_GAP
      INTEGER :: I, J
      REAL :: S
      ! cross-column: G(:,I) uses G(:,J) on the RHS
      DO I = 1, 3
        G(:,I) = G(:,I) - G(:,J) * S
      ENDDO
      END SUBROUTINE

      PROGRAM P_GAP
      USE M_GAP
      INTEGER :: J
      G(1,1)=10.0; G(2,1)=20.0; G(3,1)=30.0
      G(1,2)=1.0;  G(2,2)=2.0;  G(3,2)=3.0
      G(1,3)=0.5;  G(2,3)=0.5;  G(3,3)=0.5
      J = 2
      CALL COLEXPR(2.0, J)
      PRINT *, G(1,1), G(2,1), G(3,1)
      PRINT *, G(1,2), G(2,2), G(3,2)
      PRINT *, G(1,3), G(2,3), G(3,3)
      END
