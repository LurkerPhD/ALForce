! gap_module_var_slice_range_bound — a colon-range array section whose
! implied upper bound is a USE-imported MODULE variable.  When the section
! is passed as an actual argument, alforce lowers `PSH_MAT(:,1)` to
! `psh_mat.slice(f2c::range{1, elgp}, 1)` with the module variable emitted
! as a BARE identifier instead of F2C_ABI_MODULE(...), so the generated C++
! references an undeclared identifier inside the internal-subroutine lambda
! -> BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/UTIL/PARAM_CORDS_ACT_CORDS.f90
!   USE MODEL_STUF, ONLY : XEL, ELGP          ! internal subroutine only
!   REAL(DOUBLE) :: PSH_MAT(ELGP,IORD*IORD)
!   CALL SHP2DQ ( ..., PSH_MAT(:,1), DPSHG )
! Prod cycle: PARAM_CORDS_ACT_CORDS  Failure: BUILD_FAIL
!   PARAM_CORDS_ACT_CORDS.cpp: error: 'elgp' was not declared in this scope
!   (psh_mat.slice(f2c::range{1, elgp}, 1) inside the get_quad_coords lambda)
!
! Root cause: the colon-range implied bound of an array section is resolved
! from the declaring array's extent; that extent is a module variable whose
! expression is rendered with no F2C_ABI_MODULE mangling on the slice path.
! Note the array-DECLARATION extent in the same routine
! (f2c::arr<f2c_r8, 2> psh_mat(F2C_ABI_MODULE(model_stuf, elgp), iord*iord))
! IS mangled correctly, and an explicit 1:ELGP range in the same file
! (xel.slice(f2c::range{1, F2C_ABI_MODULE(model_stuf, elgp)}, ...)) is also
! correct -- only the colon-range (implied-bound) slice path is broken.
!
! The module variable is imported ONLY inside the internal subroutine, so the
! outer routine has no `elgp` alias in scope (an outer-level USE ... ONLY would
! generate `auto &elgp = F2C_ABI_MODULE(...)` and accidentally hide the bug).
!
! Fortran: PASS (prints PSH(1..4) = 11.0..41.0 and XEA(1..4) = 11.0..41.0)
! alforce: FAIL (BUILD_FAIL: 'elgp' was not declared in this scope)

module gap_slice_bound_mod
  implicit none
  integer :: elgp = 4
end module gap_slice_bound_mod
