! gap_module_param_cross_module_shape — see mod_cnt.f90 header.
      SUBROUTINE FILL_ERR ( I )
      USE GAP_CNT_CONST, ONLY : MEFE
      USE GAP_ERR_ARRAYS, ONLY : EMG_IFE
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: I
      EMG_IFE(I,1) = 1931
      IF (MEFE > 0) THEN
         EMG_IFE(1,2) = 7
      ENDIF
      END SUBROUTINE FILL_ERR
