! gap_module_array_whole_arg — converted subroutine that USE-imports a
! cross-file module ALLOCATABLE array IV and passes it as a WHOLE-ARRAY
! actual argument to another subroutine:
!   CALL SUM_ARR(IV, N)
!
! alforce lowers the whole-array argument to
!   F2C_ABI_MODULE(gap_arr_mod, iv).data()
! (a CppDataRef) because the module is in the conversion set and IV is
! collected as an is_array global.  But the using unit's extern declaration
! for a cross-file ALLOCATABLE (deferred-shape) array is
!   extern f2c::fortran_array<f2c_integer, 1> F2C_ABI_MODULE(gap_arr_mod, iv);
! and f2c::fortran_array (a native-Fortran descriptor view) has NO `data()`
! method (only `base()`).  g++ rejects the call with
! "expression cannot be used as a function".
!
! Source: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
!   USE SPARSE_MATRICES, ONLY : I_KLL, J_KLL, SYM_KLL, ...
!   CALL MATADD_SSS_NTERM ( NDOFL, 'KLL', NTERM_KLL, I_KLL, J_KLL, SYM_KLL, ... )
! Prod cycle: LK4/EIG_LANCZOS_ARPACK_ADAPTIVE  Failure: BUILD_FAIL
!   error: expression cannot be used as a function
subroutine fill_arrays(n)
  use gap_arr_mod, only: iv
  implicit none
  integer :: n
  call sum_arr(iv, n)
end subroutine fill_arrays

subroutine sum_arr(a, n)
  implicit none
  integer :: a(*)
  integer :: n
  if (a(1) == 42) then
    write(6,'(a)') 'PASS'
  else
    write(6,'(a)') 'FAIL'
  endif
end subroutine sum_arr
