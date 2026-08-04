C gap_alg13.f — source: benchmarks/NASTRAN-95/source/mis/alg13.f
C production cycle: alg13   failure: BUILD_FAIL
C
C Root cause: a WRITE statement with an implied-DO list is lowered to a
C local variable  `auto _f2c_wtmp_N = f2c::ido(...)`  inside the function
C body (src/lowering/expr_hir.py _lower_implied_do).  A preceding
C IF (...) GO TO <label> whose target label lies AFTER that declaration
C jumps across its initialization, so g++ rejects the generated code:
C   error: jump to label 'label_100' crosses initialization of '_f2c_wtmp_N'
C
C Original pattern (alg13.f lines 724-733):
C      IF (IPRINT .GE. 2) GO TO 1090
C      WRITE  (LOG2,1070)
C 1070 FORMAT (...)
C      WRITE (LOG2,1080) (J,XSEMI(IBL,J),YSEMI(IBL,J),XSEMJ(IBL,J),
C     1                   YSEMJ(IBL,J),J=1,31)
C 1080 FORMAT (...)
C 1090 SSURF = AXIALC
      SUBROUTINE GAP_ALG13 (IPRINT, X, Y)
      DIMENSION X(31), Y(31)
      DO 5 J = 1,31
      X(J) = FLOAT(J)
      Y(J) = FLOAT(J)*2.0
5     CONTINUE
      IF (IPRINT .GE. 2) GO TO 100
      WRITE (6,10) (J, X(J), Y(J), J=1,31)
10    FORMAT (I5, 2F10.5)
100   CONTINUE
      RETURN
      END
C
      PROGRAM MAIN
      DIMENSION X(31), Y(31)
      CALL GAP_ALG13 (1, X, Y)
      PRINT *, 'GAP_ALG13 OK'
      END
