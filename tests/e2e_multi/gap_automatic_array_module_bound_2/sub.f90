! gap_automatic_array_module_bound_2 — a LOCAL (non-dummy) automatic array
! whose explicit-shape extent is an ARITHMETIC EXPRESSION (n-1) over a
! USE ... ONLY imported module variable from an external (unconverted)
! module.  alforce emits the pure-symbol extent as F2C_ABI_MODULE(...) but the
! expression extent as a bare identifier (f2c::arr<f2c_i4> iexpr(n-1)) →
! undeclared identifier → BUILD_FAIL.
!
! Sibling test gap_automatic_array_module_bound covers the pure-symbol extent
! `ifail(n)` and is now PASS; the arithmetic-expression extent (n-1) still
! takes a different lowering path and fails.
!
! Source: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK.f03
!   USE SCONTR, ONLY : NDOFL
!   REAL(DOUBLE) :: DIAG(NDOFL)        ! pure symbol → F2C_ABI_MODULE(scontr, ndofl) ✓
!   REAL(DOUBLE) :: OFF_DIAG(NDOFL-1)  ! expression  → bare `ndofl-1` ✗
! (inside CONTAINS internal subr EST_NUM_EIGENS_BANDED, lowered to a lambda)
! Prod cycle: EIG_LANCZOS_ARPACK  Failure: BUILD_FAIL
!   EIG_LANCZOS_ARPACK.cpp:73: error: 'ndofl' was not declared in this scope
!   (f2c::arr<f2c_r8> off_diag(ndofl-1);)
!
! Root cause: the explicit-shape extent of a local automatic array is captured
! as a raw string (the HIR dimension's dim_expr) during declaration lowering
! and rendered into the CppArrayType.extents with no F2C_ABI_MODULE mangling
! for a USE-imported module variable when the extent is a compound expression.
! A plain expression reference to the same variable (the DO loop upper bound
! `n`) lowers through expr_hir._lower_variable and IS mangled to
! F2C_ABI_MODULE(gap_bound_mod2, n), so the divergence is specific to the
! array-extent path.
subroutine fill_arr()
  use gap_bound_mod2, only: n
  implicit none
  integer :: ifull(n)
  integer :: iexpr(n-1)
  integer :: i
  do i = 1, n
    ifull(i) = i * 10
  enddo
  do i = 1, n-1
    iexpr(i) = i * 100
  enddo
  write(6, '(i6)') ifull(n)
  write(6, '(i6)') iexpr(n-1)
end subroutine fill_arr
