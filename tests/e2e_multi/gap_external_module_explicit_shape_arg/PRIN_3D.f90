! gap_external_module_explicit_shape_arg — explicit-shape callee (native
! Fortran), the PRINCIPAL_3D counterpart: expects the raw data pointer.
      SUBROUTINE PRIN_3D ( STR, SUMV )
      REAL(8) :: STR(9)
      REAL(8) :: SUMV
      INTEGER :: I
      SUMV = 0.0D0
      DO I = 1, 9
         SUMV = SUMV + STR(I)
      ENDDO
      END SUBROUTINE PRIN_3D
