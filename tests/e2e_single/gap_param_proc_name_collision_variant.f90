! gap_param_proc_name_collision_variant — a CONTAINS-child local PARAMETER
! whose name collides with a Fortran intrinsic (SIZE).
!
! Discriminating variant for gap_param_proc_name_collision: the child-local
! PARAMETER symbol carries a disambiguated cpp_name ('size_' — intrinsic-name
! collisions get '_' from DeclResolutionPass).  Only scope-correct resolution
! (resolving the file-scope emission name in the DECLARING unit's scope, i.e.
! the CONTAINS child) can pick that cpp_name up.  A proxy that merely falls
! back on a procedure-name collision still resolves against the HOST module's
! scope, misses the child-local symbol (returns None → raw 'size'), and emits
! `static f2c_i4 size` while the use sites read 'size_' → undeclared 'size'.
!
! Expected (Fortran): prints the self-check line, exits 0.
MODULE M_VARIANT
  IMPLICIT NONE
CONTAINS
  SUBROUTINE CHECK(N)
    INTEGER, INTENT(IN) :: N
    INTEGER, PARAMETER :: SIZE = 4
    INTEGER :: ARR(SIZE)
    ARR(1) = N
    IF (SIZE .EQ. 4) THEN
      PRINT *, 'gap_param_proc_name_collision_variant ok', SIZE
    END IF
  END SUBROUTINE CHECK
END MODULE M_VARIANT

PROGRAM MAIN
  USE M_VARIANT
  IMPLICIT NONE
  CALL CHECK(7)
END PROGRAM MAIN
