! gap_module_param_cross_module_shape — the array whose shape extent is the
! USE-chained PARAMETER (MODEL_STUF.f03's EMG_IFE(MEFE,MEFEI) analog).
      MODULE GAP_ERR_ARRAYS
      USE GAP_CNT_CONST, ONLY : MEFE, MEFEI
      IMPLICIT NONE
      INTEGER :: EMG_IFE(MEFE,MEFEI)
      END MODULE GAP_ERR_ARRAYS
