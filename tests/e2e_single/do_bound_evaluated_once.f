C The DO loop control parameters are evaluated ONCE, at loop entry
C (F2018 11.1.7.4.3: the initial, terminal and step parameters are
C established before the loop is entered, and are NOT re-evaluated on
C subsequent iterations).  Assigning to a variable that the bound
C expression reads, from inside the body, must therefore not change how
C many times the loop runs.
C
C This matters for more than an odd program: the re-evaluation also forces
C the converted C++ to reload the bound -- and, for the array subscripts
C below, the array's extents -- from memory every iteration, because
C -fno-strict-aliasing (required by the void* ABI) forbids proving the
C store in the body cannot alias them.
C
C Reference: gfortran/GNU Fortran manual, "DO" -- the iteration count is
C computed once from the three parameters.
      PROGRAM DO_BOUND_EVALUATED_ONCE
      IMPLICIT NONE
      INTEGER I, K, N, STEP
      INTEGER A(5)

C     (1) terminal parameter reads a variable the body assigns
      N = 5
      K = 0
      DO I = 1, N
        K = K + 1
        N = 3
      ENDDO
      PRINT *, 'terminal-bound iterations =', K

C     (2) step parameter reads a variable the body assigns
      STEP = 1
      K = 0
      DO I = 1, 5, STEP
        K = K + 1
        STEP = 2
      ENDDO
      PRINT *, 'step-bound iterations     =', K

C     (3) terminal bound is a variable the body assigns through a dummy
      CALL RUN(N, K)
      PRINT *, 'call-bound iterations     =', K

C     (4) the count must be right for the values too
      DO I = 1, 5
        A(I) = 10*I
      ENDDO
      PRINT *, 'A =', (A(I), I = 1, 5)

      END

      SUBROUTINE RUN(N, K)
      IMPLICIT NONE
      INTEGER N, K, I
      N = 5
      K = 0
      DO I = 1, N
        K = K + 1
        N = 3
      ENDDO
      END SUBROUTINE RUN
