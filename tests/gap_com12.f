C gap_com12.f - Source: benchmarks/NASTRAN-95/source/mis/com12.f
C Prod cycle: com12  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL - ENTRY point array element swap in DO
C            loop generates incorrect code)
C
C Pattern: SUBROUTINE with ENTRY. The ENTRY shares a trailing body
C with a DO loop that does element swaps on array dummy args (DX, X).
C Codegen previously emitted lambda wrappers instead of simple
C array assignments for the ENTRY copy. The test does a 3-element
C reversal to verify correctness.
      PROGRAM GAP_COM12
      DOUBLE PRECISION DX(6)
      DX(1) = 1.0D0
      DX(2) = 2.0D0
      DX(3) = 3.0D0
      DX(4) = 4.0D0
      DX(5) = 5.0D0
      DX(6) = 6.0D0
      PRINT *, 'BEFORE:', DX(1), DX(2), DX(3), DX(4), DX(5), DX(6)
      CALL COMFIN(DX)
      PRINT *, 'AFTER: ', DX(1), DX(2), DX(3), DX(4), DX(5), DX(6)
      END

      SUBROUTINE COM12(DX)
      DOUBLE PRECISION DX(1)
      RETURN

      ENTRY COMFIN(DX)
C     Element swap in shared trailing body
      K = 3
      KK = 7
      DO 10 J = 1, K
          L = KK - J
          DA = DX(J)
          DX(J) = DX(L)
          DX(L) = DA
   10 CONTINUE
      RETURN
      END
