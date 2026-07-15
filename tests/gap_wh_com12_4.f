C gap_wh_com12_4.f - Source: benchmarks/NASTRAN-95/source/mis/com12.f
C Prod cycle: com12  Failure: BUILD_FAIL
C Fortran: OK (compile & run)
C deepf2c: FAIL (BUILD_FAIL - DX(J)=DX(L) treated as stmt func def
C          when swap is inside an enclosing DO 2300 loop with
C          IF/GOTO branches that skip to different swap variants)
C
C Pattern: SUBROUTINE with ENTRY sharing trailing body that has
C a DO loop with two swap variants selected by IF/GOTO (mirrors
C com12.f's DO 2300 with TYPEL==1/4 branches).
C Self-check: verifies element swap works correctly.
      PROGRAM GAP_WH_COM12_4
      DOUBLE PRECISION A(6)
      A(1) = 1.0D0
      A(2) = 2.0D0
      A(3) = 3.0D0
      A(4) = 4.0D0
      A(5) = 5.0D0
      A(6) = 6.0D0
      CALL SUB12(A, 6)
      PRINT *, A(1), A(2), A(3), A(4), A(5), A(6)
      END

      SUBROUTINE SUB12(A, N)
      DOUBLE PRECISION A(1)
      DOUBLE PRECISION DA, DB
      INTEGER MODE
      MODE = 1
      DO 2300 I = 1, N / 2
        IF (MODE .EQ. 1) GO TO 100
        IF (MODE .EQ. 4) GO TO 200
        K = N - I + 1
        L = K
        DA = A(I)
        A(I) = A(L)
        A(L) = DA
        GO TO 300
  100   CONTINUE
        K = N - I + 1
        L = K
        DA = A(I)
        A(I) = A(K)
        A(K) = DA
        GO TO 300
  200   CONTINUE
        J = N - I + 1
        L = J - 1
        DA = A(L)
        A(L) = A(J)
        A(J) = DA
        DA = A(L+1)
        A(L+1) = A(J-1)
        A(J-1) = DA
  300   CONTINUE
 2300 CONTINUE
      END
