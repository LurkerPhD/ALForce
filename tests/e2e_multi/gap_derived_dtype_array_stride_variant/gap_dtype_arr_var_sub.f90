! gap_derived_dtype_array_stride_variant — the converted-to-C++ file.
!
! Mirrors the base gap's SET_ARR but on a RANK-2 derived-type array: the
! per-element ``ARR2(I,J)%SID`` write goes through the variadic
! ``fortran_array::operator()(I...)``, which must index with the
! descriptor's recorded span (never sizeof(T)) once the element type
! contains ALLOCATABLE components.

      SUBROUTINE SET_ARR2

      USE GAP_DTYPE_ARR_VAR_MOD

      IMPLICIT NONE

      INTEGER :: I, J

      DO J = 1, NCOL
         DO I = 1, NROW
            ARR2(I,J)%SID = 100 + (I-1)*NCOL + J
         END DO
      END DO

      RETURN

      END SUBROUTINE SET_ARR2
