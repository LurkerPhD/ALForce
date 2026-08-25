! gap_derived_type_use_imported_kind — native Fortran side fills A(:) with
! the gfortran 16-byte-per-element layout (ALLOCATE_STF_ARRAYS/ESP role).
SUBROUTINE GAP_FILL
  USE GAP_DERIVED_MOD
  INTEGER :: K
  ALLOCATE(A(3))
  DO K = 1, 3
    A(K)%I = K
    A(K)%J = K + 10
    A(K)%X = 1.5D0 * K
  ENDDO
END SUBROUTINE GAP_FILL
