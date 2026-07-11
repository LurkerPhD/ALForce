C gap_wh_ffread.f — Source: benchmarks/NASTRAN-95/source/mis/ffread.f
C Siege cycle: ffread  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Feature: Multiple CHARACTER variables in EQUIVALENCE with C(1)
C including CX(94), A8(10), A8X(12), A5, A48, A81. The codegen
C mishandles A48 as char& instead of f2c::fstring<48>& when
C EQUIVALENCE has many variables at the same offset.
      PROGRAM GAP_WH_FFREAD
      CHARACTER*1 C(80), CX(94)
      CHARACTER*48 A48
      CHARACTER*5 A5
      CHARACTER*8 A8(10), A8X(12), A81
      CHARACTER*4 UNIVC(12)
      EQUIVALENCE (C(1),CX(1),A8(1),A8X(1),A5,A48,A81)
      INTEGER I
      A48 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890ABCDEFGH'
      READ (A48, 10) (UNIVC(I), I=1, 12)
   10 FORMAT (12A4)
      PRINT *, UNIVC(1), UNIVC(12)
      IF (UNIVC(1) .EQ. 'ABCD') PRINT *, 'OK'
      IF (UNIVC(12) .NE. 'EFGH') PRINT *, 'FAIL'
      END
