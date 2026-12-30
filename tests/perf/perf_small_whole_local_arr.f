C PERF_REPRO: small fixed-shape local numeric arrays (size 3) used in
C whole-array arithmetic and passed whole to subroutines in a hot loop
C (OpenFAST AeroDyn r_towerblade(3), MoorDyn_Misc xyz_sp(3)/u_sp(3),
C MoorDyn_Line vi(3)..aq(3)).
C
C Mechanism: _entity_used_as_whole_array rejected stack-inline f2c::own
C (farrs, 24 bytes, zero ctor/dtor overhead) whenever a small local array
C was used whole in vector arithmetic or passed to a callee, falling back
C to 184-byte f2c::arr<double, 1> with per-call resize(3) zero-fill and
C destructor release checks.  RECURSIVE keeps locals stack-allocated even
C under -fno-automatic.
      MODULE M_SMALL_WHOLE_LOCAL
      IMPLICIT NONE
      CONTAINS
      SUBROUTINE VEC3_CROSS(A, B, C)
      DOUBLE PRECISION, INTENT(IN) :: A(3), B(3)
      DOUBLE PRECISION, INTENT(OUT) :: C(3)
      C(1) = A(2)*B(3) - A(3)*B(2)
      C(2) = A(3)*B(1) - A(1)*B(3)
      C(3) = A(1)*B(2) - A(2)*B(1)
      END SUBROUTINE VEC3_CROSS

      RECURSIVE SUBROUTINE STEP_NODE(P1, P2, V1, OUT_F)
      DOUBLE PRECISION, INTENT(IN) :: P1(3), P2(3), V1(3)
      DOUBLE PRECISION, INTENT(OUT) :: OUT_F(3)
      DOUBLE PRECISION :: DR(3), U(3), W(3), F(3)
      DOUBLE PRECISION :: D

      DR = P2 - P1
      U = 0.5D0 * V1 + 0.25D0 * DR
      CALL VEC3_CROSS(DR, U, W)
      CALL VEC3_CROSS(W, DR, F)
      D = DOT_PRODUCT(DR, F) + SUM(W)
      OUT_F = F + D * 1.0D-6
      END SUBROUTINE STEP_NODE
      END MODULE M_SMALL_WHOLE_LOCAL

      PROGRAM PERF_SMALL_WHOLE_LOCAL_ARR
      USE M_SMALL_WHOLE_LOCAL
      IMPLICIT NONE
      INTEGER, PARAMETER :: NITER = 15000000
      DOUBLE PRECISION :: P1(3), P2(3), V1(3), F(3), ACC
      INTEGER :: I

      P1 = (/ 1.0D0, 2.0D0, 3.0D0 /)
      P2 = (/ 1.5D0, 2.2D0, 3.7D0 /)
      V1 = (/ 0.3D0, -0.4D0, 0.2D0 /)
      ACC = 0.0D0
      DO I = 1, NITER
        P2(1) = P2(1) + 1.0D-9
        CALL STEP_NODE(P1, P2, V1, F)
        ACC = ACC + F(1) + F(2) + F(3)
      END DO
      PRINT '(ES20.12)', ACC
      END PROGRAM PERF_SMALL_WHOLE_LOCAL_ARR
