! gap_derived_type_use_imported_kind — derived type with a USE-imported-kind
! REAL(DOUBLE) member, mirroring DERIVED_DATA_TYPES.f90's INT2_REAL1.
MODULE GAP_DERIVED_MOD
  USE GAP_KIND_MOD, ONLY : DOUBLE
  TYPE :: GAP_T
    INTEGER :: I
    INTEGER :: J
    REAL(DOUBLE) :: X
  END TYPE
  TYPE(GAP_T), ALLOCATABLE :: A(:)
END MODULE GAP_DERIVED_MOD
