! gap_module_param_cross_module_shape — native Fortran entry point.  The
! module array write happens inside FILL_ERR; correctness is implied by the
! call succeeding (Fortran reference) while the C++ build of FILL_ERR fails.
      PROGRAM DRIVER
      IMPLICIT NONE
      CALL FILL_ERR ( 2 )
      WRITE(6,'(A)') 'PASS'
      END PROGRAM DRIVER
