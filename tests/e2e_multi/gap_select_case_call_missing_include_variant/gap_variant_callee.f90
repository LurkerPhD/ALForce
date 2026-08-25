! Callee definition for the discriminating variant — converted to C++ too,
! so the call site must include its header.
      SUBROUTINE GAP_VARIANT_CALLEE ( X )
      IMPLICIT NONE
      CHARACTER(1), INTENT(IN) :: X
      WRITE(*,*) 'GAP_VARIANT_CALLEE called with ', X
      END SUBROUTINE GAP_VARIANT_CALLEE
