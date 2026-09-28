C PERF_REPRO: the shape behind MYSTRAN's 1.179, verbatim from
C Source/EMG/EMG4/MITC_TRANSFORM_B.f90.
C
C The statement that matters there is
C
C     B_TRANSFORMED(ROW,:) = B_TRANSFORMED(ROW,:)
C                            + TRANSFORM(K,I) * TRANSFORM(L,J) * B(IJ_ROW,:)
C
C run 6*3*3 = 54 times per call over a 6*ELGP-wide row, and the call itself
C is made once per element per integration point.  The converted C++ for
C that statement is already a clean fused element loop with the two scalar
C factors hoisted into `__inv0`/`__inv1` (see the corpus), so the cost is
C NOT the statement's shape.
C
C It is the SHAPE OF THE ARRAYS the statement walks.  `B_TRANSFORMED` is a
C body-local array whose extent is `6*ELGP` -- a MODULE variable, i.e. not
C a compile-time constant -- and `B` is a dummy of the same runtime extent.
C The converter therefore declares both as the owning, runtime-extent
C `f2c::arr` and reaches elements through `operator()(i, j)`, which
C recomputes `(i - _lb[0]) + (j - _lb[1]) * _dims[0]` on every access and
C must RELOAD `_dims`/`_lb` from the object each time (the project builds
C with -fno-strict-aliasing, so the store to `b_transformed` may alias
C them).  gfortran instead allocates the local once (it is static under
C -fno-automatic) and walks it with pointer induction off a single
C runtime-folded extent.
C
C Contrast with the LITERAL-extent case: there the converter folds the
C subscript to a flat constant and matches gfortran.  This file exists to
C keep the RUNTIME-extent case on the record as a measurement, because the
C two differ by an order of magnitude and only the second is hot in the
C corpus.
C
C Red criterion, measured on this file (both sides -O2, same machine,
C alternating):
C
C   gfortran     2.204e9 instructions:u      0.671 s
C   converted    8.505e9 instructions:u      3.31  s   (3.86x / 4.5x)
C   tests/perf runner (scripts_v2/test_perf.py --runs 3): wall 5.62 | cyc 5.83
C
C Both sides print the identical result, so the gap is pure overhead.  Two
C causes, each measured by patching the GENERATED code for hypothesis
C testing only (the permanent fix belongs in src/):
C
C   1. the loop bound `6 * ELGP` is re-loaded from memory EVERY iteration.
C      `ELGP` is a module variable and -fno-strict-aliasing (required by the
C      void* ABI) forbids proving the store to B_TRANSFORMED does not alias
C      it, so g++ emits `movl (%r15),%esi` plus three `lea`s to rebuild the
C      bound in the loop body -- 15% of all instructions in the function.
C      Hoisting it into a local: 8.505e9 -> 7.270e9 (-14.5%).
C   2. the element address is rebuilt per element (`b_transformed(row,_lv0)`
C      goes through operator() with runtime _dims/_lb).  Walking the row
C      through a pointer taken once (`&b_transformed(row,1)`, stride 6
C      doubles -- the row of a column-major array is STRIDED): 5.090e9
C      total (-40%).
C
C Fixing both still leaves 2.31x, and that residue is the SHAPE: gfortran
C walks the row with pointer induction and a register bound (7 instr/
C element, no address preparation per element, 2.204e9 total), which a
C stride-6 C++ loop does not get from g++.
      SUBROUTINE MITC_TRANSFORM_B ( TRANSFORM, B, ELGP )

      IMPLICIT NONE

      INTEGER          ELGP
      REAL*8           B(6,6*ELGP)
      REAL*8           TRANSFORM(3,3)
      REAL*8           B_TRANSFORMED(6,6*ELGP)

      INTEGER          I,J,K,L
      INTEGER          INDEX1(6)
      INTEGER          INDEX2(6)
      INTEGER          ROWS(3,3)
      INTEGER          ROW
      INTEGER          IJ_ROW

      INDEX1 = (/ 1, 2, 3, 1, 2, 1 /)
      INDEX2 = (/ 1, 2, 3, 2, 3, 3 /)

      ROWS = RESHAPE((/ 1, 4, 6, 4, 2, 5, 6, 5, 3 /), SHAPE(ROWS))

      B_TRANSFORMED(:,:) = 0.0D0

      DO ROW=1,6
        K = INDEX1(ROW)
        L = INDEX2(ROW)
        DO I=1,3
          DO J=1,3
            IJ_ROW = ROWS(I,J)
            B_TRANSFORMED(ROW,:) = B_TRANSFORMED(ROW,:)
     &        + TRANSFORM(K,I) * TRANSFORM(L,J) * B(IJ_ROW,:)
          ENDDO
        ENDDO
      ENDDO

      B(:,:) = B_TRANSFORMED(:,:)

      RETURN

      END SUBROUTINE MITC_TRANSFORM_B

      PROGRAM PERF_RUNTIME_EXTENT_LOCAL

      IMPLICIT NONE

      INTEGER          NITER, ELGP, ITER, I, J
      PARAMETER (NITER=20000)
      REAL*8           B(6,288), TR(3,3), SINK

      ELGP = 48

      DO I = 1, 6
        DO J = 1, 288
          B(I,J) = 0.1D0*I + 0.01D0*J
        ENDDO
      ENDDO
      DO I = 1, 3
        DO J = 1, 3
          TR(I,J) = 0.0D0
        ENDDO
        TR(I,I) = 1.0D0
      ENDDO

      SINK = 0.0D0
      DO ITER = 1, NITER
        CALL MITC_TRANSFORM_B ( TR, B, ELGP )
        SINK = SINK + B(1,1) + B(6,288)
      ENDDO

      PRINT *, 'sink =', SINK
      DO I = 1, 6
        PRINT *, 'row', I, B(I,1), B(I,144), B(I,288)
      ENDDO

      END PROGRAM PERF_RUNTIME_EXTENT_LOCAL
