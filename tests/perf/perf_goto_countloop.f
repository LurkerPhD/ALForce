C PERF_REPRO: Fortran GO TO counting loop over DUMMY-ARG arrays (the gmmats
C inner idiom), converted to C++ where the dummy args become f2c::arr views
C and the goto shape survives.  gfortran strength-reduces the variable-stride
C goto loop over the pointer args; the C++ goto + arr-view operator()
C combination does not optimize as well.  Isolates the goto+view interaction
C (pure goto over locals is fast, plain view over a for-loop is fast — the
C loss needs both).
C PERF_XFAIL   (known-slow: goto-counting-loop + dummy-arg arr view.
C              Remove when ratio passes; target <=1.1x.)
      SUBROUTINE GOTOVIEW(A, B, C, KLIM, ILIM, JLIM, INCKA, INCKB)
      DIMENSION A(1), B(1), C(1)
      INTEGER I, J, K, IA, JB, IJ, KLIM, ILIM, JLIM, INCKA, INCKB
      IJ = 0
      IA = 0
      I = 0
   50 I = I + 1
      IA = IA + 32
      J = 0
   60 J = J + 1
      IJ = IJ + 1
      JB = J * 32 - 32
      K = 0
   70 K = K + 1
      IA = IA + INCKA
      JB = JB + INCKB
      C(IJ) = C(IJ) + A(IA) * B(JB)
      IF (K .LT. KLIM) GO TO 70
      IF (J .LT. JLIM) GO TO 60
      IF (I .LT. ILIM) GO TO 50
      RETURN
      END
      PROGRAM PERF_GOTO_COUNTLOOP
      IMPLICIT NONE
      INTEGER I, ITER, NITER
      REAL A(10000), B(10000), C(100), SINK
      NITER = 3000000
      DO I = 1, 10000
        A(I) = REAL(I) * 0.001
        B(I) = REAL(I) * 0.002
        C(1) = 0.0
      ENDDO
      SINK = 0.0
      DO ITER = 1, NITER
        CALL GOTOVIEW(A, B, C, 32, 3, 1, 1, 32)
        SINK = SINK + C(1)
      ENDDO
      PRINT *, 'sum =', SINK
      END
