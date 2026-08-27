! gap_matmul_module_array_rhs_variant — discriminating variant for the
! bare external-module array fix.
!
! Two patterns the fix must cover GENERICALLY (any array intrinsic, any
! array-valued whole-assignment RHS), not as matmul special cases:
!   1. s = DOT_PRODUCT(W, W) — W is a USE-imported explicit-shape module
!      array (bare C array `extern f2c_double ...[4]`, no to_arr()).  A
!      matmul-only special case leaves this a BUILD_FAIL.
!   2. ALPVEC = TRANSPOSE(T1) — whole-array assignment whose RHS is a
!      non-matmul array-valued intrinsic (returns an f2c::arr).  A
!      matmul-only whole-assign special case leaves the per-element fill
!      loop `alpvec[i] = transpose(...)` (a type error).
module gap_mm_rhs_mod_v
  implicit none
  double precision :: alpvec(6,4)
  double precision :: w(4)
end module gap_mm_rhs_mod_v
