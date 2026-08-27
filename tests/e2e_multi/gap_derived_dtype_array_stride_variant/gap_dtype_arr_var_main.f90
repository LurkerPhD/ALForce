! gap_derived_dtype_array_stride_variant — main driver.
!
! Allocates ARR2(2,2) and ARR2(1,1)%DATA(2) on the Fortran side, calls the
! converted SET_ARR2, then checks through native-Fortran CHECK_ARR2.

      PROGRAM GAP_DTYPE_ARR_VAR_MAIN

      USE GAP_DTYPE_ARR_VAR_MOD

      IMPLICIT NONE

      LOGICAL :: OK

      NROW = 2
      NCOL = 2
      ALLOCATE ( ARR2(2,2) )
      ALLOCATE ( ARR2(1,1)%DATA(2), ARR2(2,2)%DATA(2) )
      ARR2(1,1)%DATA(1) = 7.5D0
      ARR2(2,2)%DATA(1) = 9.0D0

      CALL SET_ARR2

      CALL CHECK_ARR2 ( OK )

      IF (OK) THEN
         WRITE(*,'(A)') 'PASS'
      ELSE
         WRITE(*,'(A)') 'FAIL'
      ENDIF

      END PROGRAM GAP_DTYPE_ARR_VAR_MAIN
