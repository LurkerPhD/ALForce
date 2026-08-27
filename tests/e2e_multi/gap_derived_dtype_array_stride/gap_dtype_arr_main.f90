! gap_derived_dtype_array_stride — main driver.
!
! Allocates ARR(2) and ARR(1)%DATA(2) on the Fortran side (mirroring
! ALLOCATE_MODEL_STUF / LINK4's per-subcase result buffers), calls the
! converted SET_ARR, then checks through native-Fortran CHECK_ARR.

      PROGRAM GAP_DTYPE_ARR_MAIN

      USE GAP_DTYPE_ARR_MOD

      IMPLICIT NONE

      LOGICAL :: OK

      NSUB = 2
      ALLOCATE ( ARR(2) )
      ALLOCATE ( ARR(1)%DATA(2), ARR(2)%DATA(2) )
      ARR(1)%DATA(1) = 7.5D0
      ARR(2)%DATA(1) = 9.0D0

      CALL SET_ARR

      CALL CHECK_ARR ( OK )

      IF (OK) THEN
         WRITE(*,'(A)') 'PASS'
      ELSE
         WRITE(*,'(A)') 'FAIL'
      ENDIF

      END PROGRAM GAP_DTYPE_ARR_MAIN
