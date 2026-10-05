C gap_wh_outpt4_2.f — Source: benchmarks/NASTRAN-95/source/mis/outpt4.f
C Prod cycle: outpt4  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C alforce:   FAIL (BUILD_FAIL)
C
C Extended from existing gap_wh_outpt4.f which doesn't reproduce the bug.
C Root cause: codegen creates f2c::arr<f2c_integer, 2> tab1(..., {10, 9})
C for TAB1(6), a 1D array. The 1-arg call tab1(i) then fails the static
C assertion "1-arg call requires 1D array".
C
C The bug is triggered by the combination of COMMON /ZZZZZZ/ + EQUIVALENCE
C that links multiple typed arrays (X, XNS, IX, DX). The codegen's
C _equiv_orig_dims dict picks up wrong dimensions for TAB1.
      PROGRAM GAP_WH_OUTPT4_2
      LOGICAL          SPARSE,BO,SP,DP,CP
      INTEGER          P1,P2,P3,BUF1,D,ZERO,TRL(8),NAME(2),NONE(2),
     1                 IX(3),BLOCK(20),INP(13),SUB(2),TAB1(6),TAB2(6)
      REAL             XNS(1)
      DOUBLE PRECISION DX(1),DXNS(1)
      CHARACTER*6      DNS,SPA,DS
      COMMON /ZZZZZZ/  X(1)
      EQUIVALENCE      (X(1),XNS(1))
      EQUIVALENCE      (X(1),IX(1),DX(1)),(XNS(1),DXNS(1)),(NM1,NAME(1))
      DATA    TAB1  /  4HKELM,4HMELM,4HBELM,4HKDIC,4HMDIC,4HBDIC/,
     1        TAB2  /  4HHKEL,4HHMEL,4HHBEL,4HHKDI,4HHMDI,4HHBDI/
      DATA    NAME  / 4HKELM, 4HDUMY /
      DATA    NONE  ,  SUB  / 4H (NO,4HNE) ,4HOUTP,4HT4   /
      DATA    DNS   ,  SPA  / 'DENSE ', 'SPARSE' /
      NM1 = NAME(1)
      DO 100 I = 1, 6
      IF (NM1 .EQ. TAB1(I)) THEN
        PRINT *, 'PASS: TAB1 match at', I
        GO TO 200
      ENDIF
  100 CONTINUE
      PRINT *, 'FAIL: no TAB1 match'
      STOP
  200 DO 300 I = 1, 6
      IF (NM1 .EQ. TAB2(I)) THEN
        PRINT *, 'PASS: TAB2 match at', I
        GO TO 400
      ENDIF
  300 CONTINUE
      PRINT *, 'FAIL: no TAB2 match'
  400 CONTINUE
      END
