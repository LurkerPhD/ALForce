C gap_wh_ffread.f — Source: benchmarks/NASTRAN-95/source/mis/ffread.f
C Siege cycle: ffread  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Feature: CHARACTER*48 A48 in EQUIVALENCE with CHARACTER*1 C(80).
C Multiple EQUIVALENCE groups in a SUBROUTINE cause deepf2c to
C allocate C standalone (arr<fstring<1>>) instead of shared
C equiv_buf. Alias a48 becomes char& from c(1) instead of
C f2c::fstring<48>&, making f2c::read_str(a48) fail to compile.
      SUBROUTINE GAP_WH_FFREAD (*)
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
      END
