! gap_module_param_array_value_ref — native Fortran entry point.
      PROGRAM DRIVER
      IMPLICIT NONE
      REAL(8) :: SSS(10), HHH(10)
      INTEGER :: I
      DO I = 1, 10
         SSS(I) = 0.0D0
         HHH(I) = 0.0D0
      ENDDO
      CALL GAUSS_ORD ( 2, SSS, HHH )
      DO I = 1, 10
         WRITE(6,'(2F20.12)') SSS(I), HHH(I)
      ENDDO
      END PROGRAM DRIVER
