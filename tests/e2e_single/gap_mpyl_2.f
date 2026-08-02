C gap_wh_mpyl_2.f — Source: benchmarks/NASTRAN-95/source/mis/mpyl.f
C Prod cycle: mpyl  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL) — lambda generation for array ref in ENTRY shared body
C
C Root cause: When an ENTRY function doesn't have an array parameter that
C exists in the parent subroutine, the codegen creates a dummy static
C f2c::arr<n>(1, 1).  Variable dimensions are NOT tracked for this dummy.
C When the shared trailing body (from a later ENTRY) references
C C(N,M) with identifier indices, _get_var_dim('c') returns [] for the
C dummy, causing the codegen to treat C(N,M)=expr as a statement function
C definition, generating:
C   auto c = [&](f2c_integer n, f2c_integer m) -> f2c::arr<f2c_real, 2> {
C       return expr;
C   };
C which g++ rejects because the return type doesn't match 0.0f (float).
C All dimension declarations go at the top of the subroutine, shared
C by all ENTRY points.  ENT0 does NOT have C/N/M/A as parameters, so
C deepf2c generates dummy static f2c::arr(1,1) for them.  The shared
C trailing body (ENT1's code) in ENT0 then references C(N,M) where N,M
C are identifiers — codegen treats this as a statement function and
C emits an invalid lambda.
      SUBROUTINE SUB(A, N, M, C)
      DIMENSION A(N,M), C(N,M)
      C(1,1) = A(1,1)
      RETURN

      ENTRY ENT0
      RETURN

      ENTRY ENT1(A, N, M, C)
      C(N,M) = A(N,M)
      RETURN
      END

      PROGRAM MAIN
      DIMENSION A(3,3), C(3,3)
      A(1,1) = 42.0
      CALL SUB(A, 3, 3, C)
      IF (C(1,1) .EQ. 42.0) THEN
        PRINT *, 'PASS: SUB'
      ELSE
        PRINT *, 'FAIL: SUB'
      END IF
      END
