! gap_derived_dtype_array_stride — the converted-to-C++ file.
!
! Mirrors BD_EIGRL.f90's per-subcase EIG_PARAMS capture loop: write
! ARR(I_SUB)%SID for every subcase.  In the mixed build this runs as C++,
! indexing the native-Fortran ARR descriptor with the wrong element stride
! (sizeof of the C++ struct, not the Fortran span) once ARR's element type
! contains ALLOCATABLE components.

      SUBROUTINE SET_ARR

      USE GAP_DTYPE_ARR_MOD

      IMPLICIT NONE

      INTEGER :: I_SUB

      DO I_SUB = 1, NSUB
         ARR(I_SUB)%SID = 100 + I_SUB
      END DO

      RETURN

      END SUBROUTINE SET_ARR
