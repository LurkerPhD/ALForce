! The callee: defined in its own file, so a call to it needs
! #include "gap_wf.h" in the generated caller.  Stands in for the MYSTRAN
! UTIL callees that trigger this gap.
!
! NOTE: no C-comment sequences anywhere in this file.  It is compiled with
! -cpp, and cpp does not know Fortran comments — a two-character slash-star
! in a comment (e.g. naming a source directory) opens a block comment that
! never closes: "Error: unterminated comment".  Written the long way on
! purpose (this cost a full e2e round when it was not).
      REAL FUNCTION GAP_WF ( N )
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: N
      GAP_WF = N * 2.5
      END FUNCTION GAP_WF
