! gap_module_var_param_init_use_const_variant — driver: the module variables
! of GAPVARX must keep their Fortran initial values (imported PARAMETER
! constants from GAPCONSTX), printing PASS only when all five match.
      PROGRAM MAIN
      USE GAPVARX, ONLY : WTMASSX, TSTM_DEFX, THRESHKX, CBMIN3X, ART_TRAN_KEDX
      USE GAPCONSTX, ONLY : ONEX, FIVEX, SIXX, TENTHX, TWOX, ONEPM6X
      IMPLICIT NONE
      IF (WTMASSX == ONEX .AND. TSTM_DEFX == FIVEX/SIXX .AND. &
          THRESHKX == TENTHX .AND. CBMIN3X == TWOX .AND. &
          ART_TRAN_KEDX == ONEPM6X) THEN
        WRITE(*,*) 'PASS'
      ELSE
        WRITE(*,*) 'FAIL: ', WTMASSX, TSTM_DEFX, THRESHKX, CBMIN3X, ART_TRAN_KEDX
      END IF
      END PROGRAM MAIN
