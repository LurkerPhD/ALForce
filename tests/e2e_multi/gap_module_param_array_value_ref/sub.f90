! gap_module_param_array_value_ref — see mod_gauss_const.f90 header.
      SUBROUTINE GAUSS_ORD ( KORDER, SSS, HHH )
      USE GAP_GAUSS_CONST, ONLY : SSV, HHV
      IMPLICIT NONE
      INTEGER, INTENT(IN)  :: KORDER
      REAL(8), INTENT(OUT) :: SSS(10)
      REAL(8), INTENT(OUT) :: HHH(10)
      INTEGER :: LL
      LL = KORDER + 1
      SSS(1) = SSV(LL)
      HHH(1) = HHV(LL)
      END SUBROUTINE GAUSS_ORD
