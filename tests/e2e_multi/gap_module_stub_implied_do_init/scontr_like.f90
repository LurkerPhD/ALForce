MODULE GAP_SCONTR_LIKE
  IMPLICIT NONE
! Module-level array initializers written with implied-do array
! constructors — the same pattern as MYSTRAN's SCONTR module:
!   INTEGER(LONG), PRIVATE :: I          ! only used in implied DO loops
!   CHARACTER(1) :: COMM(0:49) = (/('0', I=0,49)/)
! The module stub generator renders these as an empty array
! constructor "(//)", which gfortran rejects, so the stub .mod is
! never produced and any still-Fortran unit that USEs this module
! (directly or transitively) fails to compile.
  INTEGER, PRIVATE :: I
  CHARACTER(LEN=1) :: COMM(0:49) = (/('0', I=0,49)/)
  CHARACTER(LEN=1) :: IERRFL(10) = (/('N', I=1,10)/)
  CHARACTER(LEN=1) :: TSET_CHR_LEN = '  '
END MODULE GAP_SCONTR_LIKE
