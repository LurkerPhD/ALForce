C gap_call_extra_args — callee with 3 formals (2 int + 1 fixed-len char).
C Fixed-length CHARACTER formals do NOT read the hidden length slot in
C gfortran implicit-interface calls, so the surplus actual is harmless.
      SUBROUTINE CALLEE(A, B, FILL4)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: A, B
      CHARACTER(LEN=4), INTENT(IN) :: FILL4
      PRINT *, 'A=', A, ' B=', B, ' FILL4=[', FILL4, ']'
      RETURN
      END
