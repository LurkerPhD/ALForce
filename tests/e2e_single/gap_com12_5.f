C gap_wh_com12_5.f — Source: benchmarks/NASTRAN-95/source/mis/com12.f
C Prod cycle: com12  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C alforce:   PASS (bug was fixed between prod cycle and this test)
C
C Pattern: SUBROUTINE with DOUBLE PRECISION DX(12), ENTRY sharing
C trailing body. DO 2300 loop with IF/GOTO to 2095/2061 branches.
C Inner DO 2090/2092/2097 loops use DX(J)=DX(L) element swap.
C Before fix: codegen treated DX(J)=DX(L) as stmt func def.
C Self-check: verify DX array after swap.
      PROGRAM GAP_WH_COM12_5
      DOUBLE PRECISION DX(12)
      DX(1) = 1.0D0
      DX(2) = 2.0D0
      DX(3) = 3.0D0
      DX(4) = 4.0D0
      DX(5) = 5.0D0
      DX(6) = 6.0D0
      DX(7) = 7.0D0
      DX(8) = 8.0D0
      DX(9) = 9.0D0
      DX(10) = 10.0D0
      CALL SUB12(DX, 4)
      PRINT *, DX(1), DX(2), DX(3), DX(4),
     1        DX(5), DX(6), DX(7), DX(8)
      END

      SUBROUTINE SUB12(DX, NCOL)
      DOUBLE PRECISION DX(12), DA
      INTEGER TYPEL, KK, K, L, J, I
      TYPEL = 1
      KK = 2 * NCOL + 1
      K = NCOL
      IF (NCOL .EQ. 2) GO TO 100
      PRINT *, 'MAIN BODY'
      RETURN
  100 CONTINUE
      RETURN
C
C ENTRY sharing trailing body with swap loops
      ENTRY SUB12E(DX, NCOL)
      TYPEL = 1
      IF (TYPEL .NE. 0) GO TO 2005
      RETURN
 2005 CONTINUE
      KK = NCOL * 2 + 1
      K = NCOL
      DO 2300 I = 1, NCOL
        KK = KK - 1
        K = KK / 2
        KK = KK + 1
        IF (TYPEL .EQ. 1) GO TO 2095
        IF (TYPEL .EQ. 4) GO TO 2061
        DO 2090 J = 1, K
          L = KK - J
          DA = DX(J)
          DX(J) = DX(L)
 2090   DX(L) = DA
        GO TO 2100
 2061   CONTINUE
        KK = KK + KK - 1
        K = K + K
        DO 2092 J = 1, K, 2
          L = KK - J - 1
          DA = DX(L)
          DX(L) = DX(J)
          DX(J) = DA
          DA = DX(L + 1)
          DX(L + 1) = DX(J + 1)
 2092   DX(J + 1) = DA
        GO TO 2100
 2095   CONTINUE
        DO 2097 J = 1, K
          L = KK - J
 2097   DX(L) = DX(J)
 2100   CONTINUE
 2300 CONTINUE
      PRINT *, 'SWAP DONE'
      END
