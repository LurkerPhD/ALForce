C gap_wh_mpyl.f — Source: benchmarks/NASTRAN-95/source/mis/mpyl.f
C Siege cycle: mpyl  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C DIMENSION D(NROWA,NCOLA) where NROWA/NCOLA are subroutine
C parameters.  The ENTRY function emits arr_view constructors
C using NROWA/NCOLA before their void* casts appear, so they
C are not yet declared when used.
      SUBROUTINE SUB(NCOLA,NROWA)
      DIMENSION D(NROWA,NCOLA)
      ENTRY ENT(D,NCOLA,NROWA)
      D(1,1) = NCOLA + NROWA
      END

      PROGRAM MAIN
      DIMENSION D(2,2)
      CALL ENT(D,1,2)
      PRINT *, D(1,1)
      END
