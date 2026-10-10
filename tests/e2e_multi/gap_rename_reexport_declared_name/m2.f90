! m2 reaches m1's `v` through a RENAMED use: the accessible name in m2 is
! `w`, the declaring spelling is still `v`.  Re-exporting `w` is what makes
! the two spellings diverge in the consumer's export set.
module gap_reexp_m2
  use gap_reexp_m1, only: w => v
  implicit none
end module gap_reexp_m2
