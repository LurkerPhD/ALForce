! The callee — defined in its own file, so a call to it needs
! #include "gap_wf.h" in the generated caller.  Stands in for the MYSTRAN
! UTIL/*.f90 callees that trigger this gap.
      REAL FUNCTION GAP_WF ( N )
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: N
      GAP_WF = N * 2.5
      END FUNCTION GAP_WF
