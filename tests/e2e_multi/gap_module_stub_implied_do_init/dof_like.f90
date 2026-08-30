MODULE GAP_DOF_LIKE
! Fortran consumer of the converted module (analogous to MYSTRAN's
! Interfaces .f90 units which USE DOF_TABLES).  GAP_SCONTR_LIKE is converted
! to C++ but its module stub fails to compile (empty array constructor
! "(//)"), so no gap_scontr_like.mod exists and this unit fails:
!   Fatal Error: Cannot open module file 'gap_scontr_like.mod'
!                 for reading at (1): No such file or directory
  USE GAP_SCONTR_LIKE, ONLY: TSET_CHR_LEN
  IMPLICIT NONE
  CHARACTER(LEN(TSET_CHR_LEN)), ALLOCATABLE :: TSET(:)
END MODULE GAP_DOF_LIKE
