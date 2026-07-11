C gap_wh_ffread.f — Source: benchmarks/NASTRAN-95/source/mis/ffread.f
C Siege cycle: ffread  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Feature: Variable used as WRITE() unit number, only appears in
C DATA statement with no explicit type declaration (IMPLICIT).
C deepf2c must emit a declaration for DATA-only implicit vars.
C Extracted from ffread.f lines 53, 61, 192.
      SUBROUTINE GAP_WH_FFREAD
      IMPLICIT INTEGER (A-Z)
      DATA LOUT / 6 /
      WRITE (LOUT, *) 'HELLO FROM LOUT'
      END
