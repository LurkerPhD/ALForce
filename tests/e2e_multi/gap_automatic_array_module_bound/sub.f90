! gap_automatic_array_module_bound — a LOCAL (non-dummy) automatic array whose
! explicit-shape extent references a USE ... ONLY imported module variable from
! an external (unconverted) module.  deepf2c emits the extent as a bare
! identifier (f2c::arr<f2c_i4> ifail(n)) instead of F2C_ABI_MODULE(...), so the
! generated C++ references an undeclared identifier → BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/LK4/EIG_GIV_MGIV.f90
!   USE SCONTR, ONLY : NDOFL
!   INTEGER(LONG) :: IFAIL(NDOFL)
!   INTEGER(LONG) :: Q(NDOFL,NDOFL)
!   INTEGER(LONG) :: WORK(7*NDOFL)
! Prod cycle: EIG_GIV_MGIV  Failure: BUILD_FAIL
!   EIG_GIV_MGIV.cpp: error: 'ndofl' was not declared in this scope
!   (static f2c::arr<f2c_i4> ifail(ndofl); / q(ndofl, ndofl) / work(7*ndofl))
!
! Root cause: the explicit-shape extent of a local automatic array is captured
! as a raw string (the HIR dimension's dim_expr) during declaration lowering
! and rendered into the CppArrayType.extents with no F2C_ABI_MODULE mangling
! for a USE-imported module variable.  A plain expression reference to the
! same variable (the DO loop upper bound `n`) lowers through
! expr_hir._lower_variable and IS mangled to F2C_ABI_MODULE(gap_bound_mod, n),
! so the divergence is specific to the array-extent path.
subroutine fill_arr()
  use gap_bound_mod, only: n
  implicit none
  integer :: ifail(n)
  integer :: i
  do i = 1, n
    ifail(i) = i * 10
  enddo
  write(6, '(i6)') ifail(n)
end subroutine fill_arr
