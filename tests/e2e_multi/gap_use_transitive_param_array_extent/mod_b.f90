! gap_use_transitive_param_array_extent — 中间传递模块
! （模拟 MYSTRAN 的 MODEL_STUF.f03：USE SCONTR, ONLY : ... METYPE ...）
      MODULE MOD_B
      USE MOD_A, ONLY: METYPE
      IMPLICIT NONE
      END MODULE MOD_B
