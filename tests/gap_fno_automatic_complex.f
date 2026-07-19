C Test: -fno-automatic implicit SAVE with cross-call state
C The test framework builds Fortran with -fno-automatic (all locals
C are implicitly SAVE'd). The generated C++ should also mark all
C local variables as 'static' to match this behavior.
C
C This subroutine uses variable N to accumulate across calls,
C testing that the generated C++ uses 'static' for implicit locals.
C NEEDS_FNO_AUTOMATIC
            SUBROUTINE ACCUM(N)
            IMPLICIT INTEGER (A-Z)
            NTOT = NTOT + N
            WRITE(6, 10) NTOT
   10 FORMAT(I10)
            RETURN
            END
            PROGRAM MAIN
            CALL ACCUM(1)
            CALL ACCUM(2)
            CALL ACCUM(3)
            CALL ACCUM(4)
            END
