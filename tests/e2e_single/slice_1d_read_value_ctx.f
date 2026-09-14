C gap_slice_1d_read_value_ctx — rank-1 numeric array-section READS in VALUE
C contexts: SUM(A(1:5)) (was compile-fail — slice_proxy not accepted by sum),
C WRITE A(5:) (was whole array), SUM(B(:5)) on B(0:9) (bare-':' must read row 0),
C and a call-arg section actual (must alias parent storage for write-back).
C Round-13 R13-D4.
      PROGRAM SLICE_1D_READ_VALUE
      INTEGER A(9), B(0:9), I, K
      A = (/ (I, I = 1, 9) /)
      B = (/ (I, I = 0, 9) /)
      K = 5
      PRINT *, SUM(A(1:K))
      WRITE(*,*) A(K:)
      PRINT *, SUM(B(:K))
      CALL SUB(A(3:7))
      PRINT *, A
      END
      SUBROUTINE SUB(X)
      INTEGER X(5)
      X = X * 10
      END
