! First re-export hop: the accessible name in m2 is `w`, the declaring
! spelling is still `v`.
module gap_reexp_var_m2
  use gap_reexp_var_m1, only: w => v
  implicit none
end module gap_reexp_var_m2
