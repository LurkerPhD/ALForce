! Fortran consumer of the converted module (analogous to MYSTRAN's
! Interfaces .f90 units that USE DOF_TABLES).  GAP_SCONTR_LIKE_VARIANT is
! converted to C++, so this unit resolves it through the pipeline-compiled
! module stub .mod; COMM must still carry its declared initializer through
! the stub declaration view.
MODULE GAP_CONSUMER_VARIANT
  USE GAP_SCONTR_LIKE_VARIANT, ONLY: COMM, IERRFL
  IMPLICIT NONE
END MODULE GAP_CONSUMER_VARIANT
