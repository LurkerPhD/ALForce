C gap_c_libfunc_collision.f -- source: benchmarks/NASTRAN-95/source/mis/crspld.f
C EDD cycle: crspld/crspls  failure: BUILD_FAIL (bisect 20260805)
C
C SAVE variable whose name collides with a C library function:
C   INTEGER TIMES
C   SAVE TIMES
C   DATA TIMES / 0 /
C alforce emits  static f2c_integer times = 0;  → collides with the
C POSIX function 'clock_t times(struct tms*)' → 'times' redeclared as
C different kind of entity.
C
C Expected (Fortran): prints 1 then 2 (SAVE retains the value).
      SUBROUTINE GAP_SUB
      INTEGER TIMES
      SAVE TIMES
      DATA TIMES / 0 /
      TIMES = TIMES + 1
      PRINT *, TIMES
      END
      PROGRAM GAP_MAIN
      CALL GAP_SUB
      CALL GAP_SUB
      END
