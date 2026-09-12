! gap_native_module_chained_param — the converted unit.  Every reference is a
! USE ... ONLY imported native-module PARAMETER that must be INLINED as a
! literal: `total` folds through `base` and `half` folds through `total`, so a
! derivation that renders each constant independently cannot produce them.
subroutine show_params(k_total, k_half)
  use gap_chain_mod, only: total, half
  implicit none
  integer, intent(out) :: k_total, k_half

  k_total = total
  k_half  = half
end subroutine show_params
