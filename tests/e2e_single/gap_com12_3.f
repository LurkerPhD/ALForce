C gap_wh_com12_3.f - Source: benchmarks/NASTRAN-95/source/mis/com12.f
C Prod cycle: com12  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C alforce:   FAIL (BUILD_FAIL - confusing DX(J)=DX(L) as stmt func def)
C
C Pattern: SUBROUTINE COM12 with ENTRY COMFIN sharing trailing body.
C The trailing body contains DO loops with element swaps on ENTRY
C array params (DX, X). alforce misidentifies DX(J)=DX(L) as a
C statement function definition because _param_dims may not include
C the ENTRY params when processing the shared body statements.
C
C Self-check: Com12 path does simple work. COMFIN path does swaps.
      PROGRAM GAP_WH_COM12_3
      DOUBLE PRECISION DX(6)
      DX(1) = 1.0D0
      DX(2) = 2.0D0
      DX(3) = 3.0D0
      DX(4) = 4.0D0
      DX(5) = 5.0D0
      DX(6) = 6.0D0
      CALL COM12(DX)
      PRINT *, DX(1), DX(2), DX(3), DX(4), DX(5), DX(6)
      CALL COMFIN(DX, 7)
      PRINT *, DX(1), DX(2), DX(3), DX(4), DX(5), DX(6)
      END

      SUBROUTINE COM12(DX)
      DOUBLE PRECISION DX(1)
      DOUBLE PRECISION DA
      INTEGER KK
      PRINT *, 'COM12 MAIN PATH'
      RETURN
C
C COMFIN entry - shares trailing body with COM12
      ENTRY COMFIN(DX, KK)
C Shared trailing body: element swap loop using integer KK
      DO 2090 J = 1, 3
        L = KK - J
        DA = DX(J)
        DX(J) = DX(L)
        DX(L) = DA
 2090 CONTINUE
      END
