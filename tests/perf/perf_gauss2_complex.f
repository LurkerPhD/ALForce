C PERF_REPRO: Gaussian elimination on fixed-extent complex 2-D arrays.
C Origin: NASTRAN mis/gauss2.f (SOL9 flutter hot kernel) — COMPLEX A(20,1),
C local DOUBLE COMPLEX DA(20,30), dense Gauss elimination.  deepf2c lowers
C DA to a STATIC f2c::arr<f2c_dcomplex,2> whose accessor members (_dims/_lb/
C _owns/_p) live in .bss and are reloaded + re-tested per element access in
C the inner elimination loop (da(m,l)-=da(m,i)*da(i,l)); gfortran uses a
C flat static complex[600] with pointer induction.  Measured 2.8x on the
C standalone kernel; in the SOL9 deck gauss2_ inflates 7% -> 16% (2.3x).
C PERF_XFAIL   (known-slow: static owning 2-D complex array element access
C              in a dense kernel.  Remove when ratio passes; target <=1.1x.)
      PROGRAM PERF_GAUSS2_COMPLEX
      IMPLICIT NONE
      INTEGER I, NITER
      COMPLEX A(20,30)
      NITER = 20000
      DO I = 1, 20
        A(I,1) = CMPLX(1.0, 0.0)
      ENDDO
      DO I = 1, NITER
        CALL GAUSS2(A, 8, 12)
      ENDDO
      PRINT *, 'sink', A(1,1)
      END

      SUBROUTINE GAUSS2 (A,N,N2)
      COMPLEX A(20,1)
      DOUBLE COMPLEX DA(20,30)
      DO 5 I = 1, N
      DO 5 J = 1, N2
      DA(I,J) = A(I,J)
5     CONTINUE
      DO 100 I=1,N
      K=I+1
      DO 10 J=K,N2
   10 DA(I,J)=DA(I,J)/DA(I,I)
      DO 30 M=1,N
      IF(M.EQ.I) GO TO 30
      DO 20 L=K,N2
   20 DA(M,L)=DA(M,L)-DA(M,I)*DA(I,L)
   30 CONTINUE
  100 CONTINUE
      DO 150 I = 1, N
      DO 150 J = 1, N2
      A(I,J) = DA(I,J)
  150 CONTINUE
      RETURN
      END
