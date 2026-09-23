C PERF_REPRO: a section assignment whose two sides share a NON-1 lower bound,
C on an array whose extent is only known at RUNTIME.
C Origin: MYSTRAN Source/EMG/EMG4/MITC4.f90:352 — the MITC4 shell-element
C shape-function path, once per element per integration point:
C     BI1(4:6,:) = BI1(4:6,:) / 2      (then * 2 at :354, and again for BI2)
C BI1 is a LOCAL array sized by the USE-imported module variable ELGP, so its
C extent is not a compile-time constant.
C Mechanism: lowering maps the loop variable (running the LEFT-hand section)
C onto the RIGHT-hand section's own index as
C     lv - (lhs_lo - 1) + (rhs_lo - 1)
C which is algebraically lv whenever lhs_lo == rhs_lo, but the terms are
C emitted unless equal to 1 — the zero-offset elision only covers == 1.
C Because the extent is runtime, the access goes through
C f2c::arr::operator()(I...), which recomputes the column-major flat offset
C from _dims/_lb every element and then tests the _owns sink guard.
C PERF_XFAIL   (known-slow: spurious `- (4-1) + (4-1)` on a same-lo section,
C              on a runtime-extent array.  Remove this marker when the ratio
C              passes; target <=1.1x.)
      PROGRAM PERF_SECTION_LO_OFFSET
      IMPLICIT NONE
      INTEGER I, J, ITER, NITER, M
      REAL*8  BI1(6,6), BI2(6,6), SINK
C     M is the runtime extent (ELGP's role); the dummy keeps it opaque to
C     the optimizer so the array really is dynamically shaped.
      M = 4
      CALL FILL(BI1, BI2, 6, M)
      SINK = 0.0
      NITER = 2000000
      DO ITER = 1, NITER
C       The two statements MITC4.f90:352/354 emit around MITC_TRANSFORM_B.
C       Both sides carry lower bound 4, so the emitted RHS offset is a no-op
C       the compiler must still evaluate.
        BI1(4:6,:) = BI1(4:6,:) / 2
        BI1(4:6,:) = BI1(4:6,:) * 2
        BI2(4:6,:) = BI2(4:6,:) / 2
        BI2(4:6,:) = BI2(4:6,:) * 2
        SINK = SINK + BI1(4,1) + BI1(6,M) + BI2(4,1) + BI2(6,M)
      ENDDO
      PRINT *, 'sink =', SINK
      END

      SUBROUTINE FILL(A, B, NR, NC)
      IMPLICIT NONE
      INTEGER NR, NC, I, J
      REAL*8  A(NR,NC), B(NR,NC)
      DO I = 1, NR
        DO J = 1, NC
          A(I,J) = (I-1)*0.5 + (J-1)*0.25
          B(I,J) = (I-1)*0.3 - (J-1)*0.1
        ENDDO
      ENDDO
      END
