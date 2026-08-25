! gap_zero_based_module_array_index_variant — multi-dimensional module array
! with MIXED non-1 lower bounds (0-based first dim, -1-based second dim).
! Discriminates the authoritative type-mapping fix (per-dimension lb) from a
! lazy proxy that only handles the single 0-based-dim case (or defaults all
! dims to 1): GRID(1,1) must read the element stored at column-major offset
! (1-0)*5 + (1-(-1)) = 7 — any wrong per-dim lower bound reads a different
! element and the R=101 / POSITIVE check fails.
MODULE GAP_VARIANT_MOD
  INTEGER :: GRID(0:2, -1:3)
END MODULE GAP_VARIANT_MOD
