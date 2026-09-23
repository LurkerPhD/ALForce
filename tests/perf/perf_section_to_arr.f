C PERF_REPRO: an array assignment whose RHS is a SECTION expression with a
C scalar — the left side is a whole array, not the section itself, so the
C section has to be materialized rather than fused.
C Origin: MYSTRAN Source/EMG/EMG4/MITC8_B.f90 — once per integration point
C inside the point loop:
C     B = B + B_1(:,:,POINT) * H_IS(POINT)
C B_1 is RANK 3 and the section is its trailing plane, so the elements are
C strided in storage; the pre-refactor codegen walked them with a running
C offset, the section form first materialized them through _flat(i), which
C pays an R-deep %// chain per element.
C Measured (2M iterations, this shape, g++ -O3): 43.5ms before, 18.3ms after;
C at -O2 (what this harness builds) 110.8ms before, 23.2ms after.
C PERF_XFAIL   (known-slow: the section is still materialized per statement —
C              to_arr() allocates a rank-1 arr every call.  Measured ratio
C              3.59x after the walk fix, ~10x before it.  Removing the
C              allocation needs the fusion to reach an ``arr`` destination,
C              not just a section one.)
      PROGRAM PERF_SECTION_TO_ARR
      IMPLICIT NONE
      INTEGER I, J, K, ITER, NITER, M, NP
      PARAMETER (M = 6*6)              ! 6*ELGP, ELGP=6 (MITC8 8 nodes)
      PARAMETER (NP = 3)               ! integration points
      REAL*8  B_1(6,M,NP), B(6,M)
      REAL*8  H_IS(NP), SINK
      NITER = 2000000
      DO K = 1, NP
        DO J = 1, M
          DO I = 1, 6
            B_1(I,J,K) = (I-1)*0.5 + (J-1)*0.25 + (K-1)*0.125
          ENDDO
        ENDDO
      ENDDO
      DO J = 1, M
        DO I = 1, 6
          B(I,J) = 0.0
        ENDDO
      ENDDO
      H_IS(1) = 0.5
      H_IS(2) = 0.25
      H_IS(3) = 0.125
      SINK = 0.0
      DO ITER = 1, NITER
C       The MITC8_B statement: the section of a RANK-3 array, scaled, added
C       into a whole RANK-2 array — not into the section itself, so the
C       section cannot be fused and must be materialized.
        B = B + B_1(:,:,2) * H_IS(2)
        SINK = SINK + B(1,1) + B(6,M)
      ENDDO
      PRINT *, 'sink =', SINK
      END
