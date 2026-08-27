! gap_matmul_module_array_rhs — MATMUL(TRANSPOSE(T1), ALPVEC) whose RHS is a
! USE-imported module array from an external (unconverted) module.  deepf2c
! emits the RHS as a bare C-array reference (sub.h declares
! `extern f2c_double F2C_ABI_MODULE(gap_matmul_rhs_mod, alpvec)[]`, a native
! array) inside a per-element wrapper loop:
!   alpvec[_f2c_wi] = f2c::matmul(f2c::transpose(t1), alpvec);
! f2c::matmul only accepts f2c::arr / to_arr()-exposing operands, so the
! generated C++ fails to compile -> BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG8/ROT_AXES_MATL_TO_LOC.f90
!   ALPVEC = MATMUL(TRANSPOSE(T1), ALPVEC)
! Prod cycle: ROT_AXES_MATL_TO_LOC  Failure: BUILD_FAIL
!   ROT_AXES_MATL_TO_LOC.cpp:223: error: no matching function for call to
!     'matmul(f2c::arr<double, 2>, double [24])'
subroutine rotate_axes ( t1 )
  use gap_matmul_rhs_mod, only : alpvec
  implicit none
  double precision :: t1(6,6)
  alpvec = matmul(transpose(t1), alpvec)
end subroutine rotate_axes
