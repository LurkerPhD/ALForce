C gap_dsqrtl_collision.f -- source: benchmarks/NASTRAN-95/source/mis/subpb.f
C EDD cycle: subpb/t3bgbs/t3bmgd  failure: BUILD_FAIL (bisect 20260805)
C
C SAVE variable whose name collides with the libm function dsqrtl:
C   DSQRTL = SQRT(1.0+DTL**2)    ! implicit DOUBLE PRECISION DSQRTL
C deepf2c emits  static f2c_real dsqrtl = {};  → collides with
C 'long double dsqrtl(long double)' → 'f2c_real dsqrtl' redeclared as
C different kind of entity.
C
C Expected (Fortran): prints the double value.
      SUBROUTINE GAP_SUB
      DOUBLE PRECISION DSQRTL
      SAVE DSQRTL
      DSQRTL = 2.0D0
      PRINT *, DSQRTL
      END
      PROGRAM GAP_MAIN
      CALL GAP_SUB
      END
