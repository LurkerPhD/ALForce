! gap_module_var_sym_extent — USE ... ONLY imports an external-module array
! whose explicit-shape extent is a symbol (n) rather than an integer literal.
! alforce emits the extern declaration as
!   extern f2c::arr<f2c_r8> F2C_ABI_MODULE(gap_sym_extent_mod, arr)(n);
! appending the extent list as a constructor/function-parameter suffix, which
! C++ parses as a function declaration with an undeclared parameter `n` →
! BUILD_FAIL.  Integer-literal extents take the raw-C-array branch, so only
! symbol extents hit this path.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG1/ELMDAT1.f90
!   USE PARAMS,          ONLY : EPSIL        ! REAL(DOUBLE) :: EPSIL(MEPSIL)
!   USE DEBUG_PARAMETERS, ONLY : DEBUG        ! INTEGER :: DEBUG(NDEBUG)
!   USE MODEL_STUF,      ONLY : EPROP, ...   ! EPROP(MEPROP), EMG_IFE(MEFE,MEFEI)
! Prod cycle: EMG1/ELMDAT1  Failure: BUILD_FAIL
!   ELMDAT1.h:43: error: 'mepsil' was not declared in this scope
!   (extern f2c::arr<f2c_r8> F2C_ABI_MODULE(params, epsil)(mepsil);)
subroutine fill_arr()
  use gap_sym_extent_mod, only: arr
  implicit none
  arr(1) = 1.0d0
  arr(2) = 2.0d0
  arr(3) = 3.0d0
end subroutine fill_arr
