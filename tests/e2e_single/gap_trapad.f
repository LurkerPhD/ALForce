C gap_wh_trapad.f — 2D array EQUIVALENCE to larger 1D array causes 2-arg call
C Source: benchmarks/NASTRAN-95/source/mis/trapad.f
C Prod cycle: trapad  Failure: BUILD_FAIL
C Fortran:   OK
C deepf2c:   FAIL (static_assert: "2-arg call requires 2D array")
C
C Root cause: When a 2D array (e.g. BMASS(12,12)) is EQUIVALENCE'd to 1D
C arrays where the LARGEST member of the equivalence group has a different
C size/shape (e.g. BMBSS(144), ACURL(208)), deepf2c codegen flattens the
C array to 1D (f2c::arr<T> bmass(N)) to accommodate the differing sizes,
C but still emits 2D subscript syntax (bmass(i, j)) which calls
C operator()(int,int) requiring a 2D array, causing static_assert failure.
      PROGRAM GAP_WH_TRAPAD
      DOUBLE PRECISION A(3,3), B(9), C(12)
      EQUIVALENCE (A(1,1), B(1), C(1))
      INTEGER I, J

      DO I = 1, 3
        DO J = 1, 3
          A(I, J) = DBLE(I * 10 + J)
        END DO
      END DO

      PRINT *, 'A(2,2) = ', A(2,2)
      PRINT *, 'B(5)   = ', B(5)
      PRINT *, 'C(5)   = ', C(5)
      IF (A(2,2) .EQ. 22.0D0 .AND. B(5) .EQ. 22.0D0) THEN
        PRINT *, 'PASS'
      ELSE
        PRINT *, 'FAIL'
      END IF
      END
