C PERF_REPRO: the shape that makes a converted element routine 3.8x larger.
C
C Source: MYSTRAN Source/EMG/EMG4/MITC_ADD_TO_B.f90, called ~400x per element
C per integration point.  It is six scalar statements over two dummy arrays:
C
C     B(1,COL,POINT) = B(1,COL,POINT) + SCALAR * TENSOR(1,1)
C     ... 6 lines ...
C
C Measured with objdump on the corpus binaries, same Fortran routine:
C
C     origin (gfortran)   22 instructions, 3x SIMD (movupd/mulpd/addpd)
C     curr   (g++)        83 instructions, scalar (mulsd/addsd)
C
C and the C++ reloads COL/POINT from memory once per statement and recomputes
C the whole index each time.  This file isolates that shape so the difference
C can be reproduced outside the corpus and then attacked.
      PROGRAM PERF_ELEM_DUMMY_UPDATE
      IMPLICIT NONE
      INTEGER NITER, ITER, COL, POINT, I
      PARAMETER (NITER=300000)
      REAL*8 B(6,48,4), T(3,3)
      REAL*8 SCALAR, SINK
      EXTERNAL MITC_ADD_TO_B

      DO POINT = 1, 4
        DO COL = 1, 48
          DO I = 1, 6
            B(I,COL,POINT) = 0.1D0*I
          ENDDO
        ENDDO
      ENDDO
      DO I = 1, 3
        T(I,1) = 1.0D0*I
        T(I,2) = 0.5D0*I
        T(I,3) = 0.25D0*I
      ENDDO

      SCALAR = 0.75D0
      SINK = 0.0D0
      DO ITER = 1, NITER
        SCALAR = 0.75D0 + 1.0D-9*ITER
        DO POINT = 1, 4
          DO COL = 1, 48
            CALL MITC_ADD_TO_B(B, POINT, COL, SCALAR, T)
          ENDDO
        ENDDO
        SINK = SINK + B(1,1,1) + B(6,48,4)
      ENDDO
      PRINT *, 'sink =', SINK
      END

      SUBROUTINE MITC_ADD_TO_B(B, POINT, COL, SCALAR, TENSOR)
C     Verbatim body shape of MYSTRAN Source/EMG/EMG4/MITC_ADD_TO_B.f90.
      IMPLICIT NONE
      INTEGER POINT, COL
      REAL*8 B(6,6*8,4), TENSOR(3,3), SCALAR

      B(1,COL,POINT) = B(1,COL,POINT) + SCALAR * TENSOR(1,1)
      B(2,COL,POINT) = B(2,COL,POINT) + SCALAR * TENSOR(2,2)
      B(3,COL,POINT) = B(3,COL,POINT) + SCALAR * TENSOR(3,3)
      B(4,COL,POINT) = B(4,COL,POINT) + SCALAR * TENSOR(1,2)
      B(5,COL,POINT) = B(5,COL,POINT) + SCALAR * TENSOR(2,3)
      B(6,COL,POINT) = B(6,COL,POINT) + SCALAR * TENSOR(1,3)
      RETURN
      END
