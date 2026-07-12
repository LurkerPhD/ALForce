C gap_wh_mpyl.f — Source: benchmarks/NASTRAN-95/source/mis/mpyl.f
C Siege cycle: mpyl  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C DIMENSION A(N,M) where N/M are parent SUBROUTINE parameters.
C ENTRY ENT passes through to shared body using A(N,M) but does
C NOT have N,M as its own parameters.  Codegen emits arr constructors
C with undefined n/m.
      SUBROUTINE SUB(A,N,M)
      DIMENSION A(N,M)
      ENTRY ENT
      PRINT *, A(N,M)
      END

      PROGRAM MAIN
      DIMENSION A(2,2)
      A(2,2) = 1.0
      CALL SUB(A,2,2)
      END
