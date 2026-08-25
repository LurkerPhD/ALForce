! gap_derived_type_use_imported_kind — converted C++ side reads A(:) that the
! native Fortran side filled (SPARSE_KGGD role).  With the wrong struct
! stride (12 B vs 16 B) every element past the first is misread → DIFF.
PROGRAM GAP_CONSUMER
  USE GAP_DERIVED_MOD
  INTEGER :: K
  CALL GAP_FILL
  DO K = 1, 3
    WRITE(*, '(I3,1X,I3,1X,F8.3)') A(K)%I, A(K)%J, A(K)%X
  ENDDO
END PROGRAM GAP_CONSUMER
