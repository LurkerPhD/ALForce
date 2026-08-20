C     gap_owning_slice_assign_dotproduct
C
C     Regression gap extracted from MYSTRAN EMG4/MITC4_CARTESIAN_LOCAL_BASIS.f90
C     (CRASHED in raasch_hook_k6rot_10.0.bdf during G-SET stiffness assembly).
C
C     Pattern: a local (owning) array is assigned a 2D-array column section
C     (Z = G(:,3)), then used in DOT_PRODUCT(Z, Z).  deepf2c lowers the section
C     to a non-owning view (f2c::arr with empty backing Eigen storage) and the
C     owning-array copy assignment copies the view's EMPTY storage instead of
C     the pointed-to elements, leaving the target's data pointer NULL; the
C     subsequent dot_product dereferences NULL -> SIGSEGV.
C
      SUBROUTINE FILL_G (G)
      DOUBLE PRECISION G(3,3)
      G(1,1) = 1.0D0
      G(2,1) = 0.0D0
      G(3,1) = 0.0D0
      G(1,2) = 0.0D0
      G(2,2) = 2.0D0
      G(3,2) = 0.0D0
      G(1,3) = 4.0D0
      G(2,3) = 5.0D0
      G(3,3) = 6.0D0
      RETURN
      END

      SUBROUTINE NORM_COL (G, ZOUT)
      DOUBLE PRECISION G(3,3)
      DOUBLE PRECISION Z(3)
      DOUBLE PRECISION ZOUT(3)
      DOUBLE PRECISION N
      Z = G(:,3)
      N = DSQRT(DOT_PRODUCT(Z, Z))
      ZOUT = Z / N
      RETURN
      END

      PROGRAM MAIN
      DOUBLE PRECISION G(3,3)
      DOUBLE PRECISION ZOUT(3)
      DOUBLE PRECISION N
      CALL FILL_G(G)
      CALL NORM_COL(G, ZOUT)
      N = DSQRT(4.0D0*4.0D0 + 5.0D0*5.0D0 + 6.0D0*6.0D0)
      WRITE(*,'(A,3F12.6)') 'Z =', ZOUT
      IF (ABS(ZOUT(1) - 4.0D0/N) .GT. 1.D-10) STOP 1
      IF (ABS(ZOUT(2) - 5.0D0/N) .GT. 1.D-10) STOP 1
      IF (ABS(ZOUT(3) - 6.0D0/N) .GT. 1.D-10) STOP 1
      WRITE(*,'(A)') 'OK'
      END
