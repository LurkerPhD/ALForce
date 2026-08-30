C gap_call_extra_args_variant — callee with 2 INTEGER formals.
      SUBROUTINE CALLEE2(A, B)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: A, B
      PRINT *, 'A=', A, ' B=', B
      RETURN
      END
