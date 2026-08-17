! gap_external_module_explicit_shape_arg — native Fortran driver (entry point).
      PROGRAM DRIVER
      REAL(8) :: SUMV
      CALL USE_STRN ( SUMV )
      WRITE(6, '(F8.1)') SUMV
      IF (ABS(SUMV - 12.0D0) < 1.0D-10) THEN
         WRITE(6, '(A)') 'GAP_SELFCHECK_PASS'
      ELSE
         WRITE(6, '(A)') 'GAP_SELFCHECK_FAIL'
      ENDIF
      END PROGRAM DRIVER
