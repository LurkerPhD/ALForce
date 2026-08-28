! gap_module_1d_slice_lhs_col_rhs — USE-imported external-module 1D array as
! the LHS of a full-slice assignment whose RHS is a 2D local-array column
! section:
!
!   STRESS(:) = STRESS_OUT(:,M)
!
! Source: benchmarks/MYSTRAN/Source/LK9/L92/OFP3_ELFE_2D.f90 (line 247)
!   USE MODEL_STUF, ONLY : ..., STRESS, ...
!   REAL(DOUBLE) :: STRESS(9)          (module variable, explicit shape)
!   REAL(DOUBLE) :: STRESS_OUT(9,MAX_STRESS_POINTS)   (local array)
! Prod cycle: L92/OFP3_ELFE_2D  Failure: BUILD_FAIL
!   OFP3_ELFE_2D.cpp:209: error: cannot convert 'f2c::arr<double, 1>' to
!   'double' in assignment
!     stress[_f2c_wi] = stress_out.slice(f2c::range{1, 9}, m);
!
! Root cause: the module array STRESS is emitted as a bare C array
! (f2c_r8 F2C_ABI_MODULE(model_stuf, stress)[9]), so the reference in the
! converted unit is `auto &stress = F2C_ABI_MODULE(...)` — a raw C-array
! reference that cannot take a whole-array copy assignment.  Lowering a
! full-slice LHS on such a reference expands it to a per-element loop
! (stress[_f2c_wi] = ...) but keeps the RHS column section as a whole
! f2c::arr<double,1> slice view, so the element assignment receives a 1D
! array where a double is expected → g++ type error.  (A local owning
! f2c::arr LHS takes the whole-slice copy path `a = b.slice(...)` and
! compiles, which is why a single-file reproduction passes.)
!
! mod.f90 stays native Fortran (not converted for linking), mirroring
! MODEL_STUF.f03 staying a native stem in the MYSTRAN mixed build; sub.f90 is
! the converted unit that references the module array.
module gap_slice_lhs_mod
  implicit none
  integer, parameter :: dbl = 8
  real(dbl) :: stress(9)
end module gap_slice_lhs_mod
