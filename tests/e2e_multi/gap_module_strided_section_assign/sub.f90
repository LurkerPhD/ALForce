! gap_module_strided_section_assign — converted unit.
!
! Source shape: a STRIDED section write whose LHS is a USE-imported
! external-module EXPLICIT-SHAPE array.
subroutine zero_odds()
  use gap_step_mod, only: tbl
  implicit none
  tbl(9:1:-2) = 0.0d0
end subroutine zero_odds
