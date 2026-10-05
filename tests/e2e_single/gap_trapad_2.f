C gap_wh_trapad_2.f — SUBROUTINE with SAVE + 2D EQUIVALENCE triggers static_assert
C Source: benchmarks/NASTRAN-95/source/mis/trapad.f
C Prod cycle: trapad  Failure: BUILD_FAIL
C Fortran:   OK
C alforce:   FAIL (static_assert: "2-arg call requires 2D array")
C
C Root cause: When a SUBROUTINE has a SAVE'd 2D array (e.g. A(4,4))
C EQUIVALENCE'd to larger 1D arrays (B(16), C(20)), alforce codegen
C allocates only a flat 1D array (to accommodate the EQUIVALENCE group)
C but does NOT create a 2D view for the SAVE'd array. The generated C++
C then emits 2D subscript syntax a(i,j) on a 1D array, causing:
C   static_assert(N == 2, "2-arg call requires 2D array")
      PROGRAM MAIN
      DOUBLE PRECISION RES(16)
      INTEGER I, J

      CALL TRAPAD_SUB(RES)

      PRINT *, 'RES(1) = ', RES(1)
      PRINT *, 'RES(6) = ', RES(6)
      PRINT *, 'RES(11)= ', RES(11)
      PRINT *, 'RES(16)= ', RES(16)
      IF (RES(1) .EQ. 1.0D0 .AND. RES(6) .EQ. 6.0D0) THEN
        PRINT *, 'PASS'
      ELSE
        PRINT *, 'FAIL'
      END IF
      END

      SUBROUTINE TRAPAD_SUB(ARR)
      DOUBLE PRECISION A(4,4), B(16), C(20)
      EQUIVALENCE (A(1,1), B(1), C(1))
      DOUBLE PRECISION ARR(16)
      INTEGER I, J
      SAVE A, B, C

      DO I = 1, 4
        DO J = 1, 4
          A(I, J) = DBLE(I * 4 + J - 4)
        END DO
      END DO

      DO I = 1, 16
        ARR(I) = B(I)
      END DO
      END
