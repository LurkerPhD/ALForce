! Definition of GAP_OUTA — stands in for MYSTRAN UTIL/OUTA_HERE.f90.  It is
! converted to C++ too, so the call site must include its header; the bug is
! that the include is missing, not that the symbol is undefined.
      SUBROUTINE GAP_OUTA ( X )
      IMPLICIT NONE
      CHARACTER(1), INTENT(IN) :: X
      WRITE(*,*) 'GAP_OUTA called with ', X
      END SUBROUTINE GAP_OUTA
