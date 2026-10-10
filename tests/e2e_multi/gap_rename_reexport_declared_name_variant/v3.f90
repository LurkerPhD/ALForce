! Second re-export hop: m3's accessible name is `x`, one hop removed from
! the declaring spelling `v` — the spelling at the reference site is a third
! name entirely, so the declaring spelling has to travel TWO hops.
module gap_reexp_var_m3
  use gap_reexp_var_m2, only: x => w
  implicit none
end module gap_reexp_var_m3
