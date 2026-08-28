! gap_derived_type_alloc_component_layout_variant — the converted target
! (mirrors LOADC.f03's writes to EIG_PARAMS(I)%STATSUB_REF, extended to a
! nested member chain: ARR(2)%I%B and ARR(2)%Q both sit AFTER an
! ALLOCATABLE component in their struct, so both offsets depend on the
! native descriptor size (72 bytes) instead of f2c::arr (32 bytes).

      SUBROUTINE GAP_DT_LAYOUT_VARIANT_SETTER

      USE GAP_DT_LAYOUT_VARIANT_MOD

      IMPLICIT NONE

      ARR(2)%I%B = 7
      ARR(2)%Q   = 9

      RETURN

      END SUBROUTINE GAP_DT_LAYOUT_VARIANT_SETTER
