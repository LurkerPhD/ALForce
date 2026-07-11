C gap_wh_ffread.f — Source: benchmarks/NASTRAN-95/source/mis/ffread.f
C Siege cycle: ffread  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Feature: Multiple EQUIVALENCE groups in a subroutine cause
C deepf2c to allocate CHARACTER array standalone (arr<fstring<1>>).
C Alias a48 should be f2c::fstring<48>&, not char&, so that
C f2c::read_str(a48, ...) compiles.
      PROGRAM GAP_WH_FFREAD
      CHARACTER*1 CB, CC, CE, C(80), TMP(8)
      CHARACTER*4 TEMP4
      CHARACTER*8 A8(10), A8X(12), A81, TEMP
      CHARACTER*5 A5
      CHARACTER*48 A48
      INTEGER KKF, FKK, UNIVC(12)
      EQUIVALENCE (C(1), A8(1), A5, A48, A81)
      EQUIVALENCE (KKF, FKK), (TEMP4, TEMP, TMP(1))
      INTEGER I
      A48 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
      READ (A48, 10) (UNIVC(I), I=1, 12)
   10 FORMAT (12A4)
      PRINT *, 'OK'
      END
