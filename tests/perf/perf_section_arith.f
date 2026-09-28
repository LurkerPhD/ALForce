C PERF_REPRO: MITC4's section-arithmetic shape, isolated.
C
C Source pattern (MYSTRAN Source/EMG/EMG4/MITC4_COVARIANT_STRAIN_...f90,
C inside the gp loop and inside the add_term_* lambdas):
C
C     DXMDRS(:,1) = X_R + S * X_D
C     DUMA = DIR_THICKNESS(GP) / 2.0 * DPSHG(IU,GP) * (-(V2(1:3,GP)))
C
C Both are 3-element whole-array expressions over a COLUMN SECTION and a
C vector SECTION.  In the generated C++ the first becomes
C
C     dxmdrs.col(1) = x_r + s * x_d;
C
C which goes through the EAGER operators: `s * x_d` allocates a result arr,
C then `x_r + <that>` allocates a second, then the 3 elements are copied into
C the column.  Two heap allocations per statement, for THREE elements.
C
C This benchmark isolates that: tiny arrays, many iterations, so the cost is
C dominated by per-statement overhead rather than by arithmetic.  If the C++
C ratio here is large, the mechanism is the temporaries, not the element loops.
C
C PERF_REPRO (not PERF_XFAIL): this one documents a shape, it is not a
C pass/fail gate for the current tree.
      PROGRAM PERF_SECTION_ARITH
      IMPLICIT NONE
      INTEGER ITER, NITER, I
      PARAMETER (NITER=2000000)
      REAL*8 X_R(3), X_S(3), X_D(3), DXMDRS(3,2)
      REAL*8 V2(3,9), DIRT(9), DPSHG(2,9), DUMA(3)
      REAL*8 R, S, SINK, C
      INTEGER GP, IU

      DO I = 1, 3
        X_R(I) = 0.1*I
        X_S(I) = 0.2*I
        X_D(I) = 0.3*I
      ENDDO
      DO GP = 1, 9
        DIRT(GP) = 0.5 + 0.01*GP
        DO I = 1, 3
          V2(I,GP) = 0.05*I + 0.001*GP
        ENDDO
        DPSHG(1,GP) = 0.3 + 0.001*GP
        DPSHG(2,GP) = 0.4 + 0.001*GP
      ENDDO

      R = 0.25
      S = 0.75
      IU = 1
      SINK = 0.0

      DO ITER = 1, NITER
        C = 1.0 + 0.0000001*ITER
        DO GP = 1, 9
C         Shape 1: column section = whole-array view + scalar*view.
C         NOTE the ARRAY syntax is the point -- spelled per element it would
C         lower to scalar code and never reach the section operators.
          DXMDRS(:,1) = X_R + S * X_D
C         Shape 2: 3-vector = scalar*scalar*(-(vector section))
          DUMA = DIRT(GP) / 2.0 * DPSHG(IU,GP) * (-(V2(:,GP)))
          SINK = SINK + C*DUMA(1) + DXMDRS(1,1) + DXMDRS(2,1)
        ENDDO
      ENDDO

      PRINT *, 'sink =', SINK
      END
