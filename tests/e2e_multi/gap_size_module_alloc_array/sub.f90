! gap_size_module_alloc_array — converted subroutine that USE-imports a
! cross-file module ALLOCATABLE array ARR and applies the SIZE() inquiry
! function to it:
!   IF (SIZE(ARR) < N) THEN ...
!
! alforce lowers SIZE() to a free-function call
!   f2c::size(arr)
! (mirroring READ_L5A_UG_FOR_SUBCASE.f90's `IF (SIZE(UG_COL) < NDOFG)`).  The
! using unit's extern declaration for a cross-file ALLOCATABLE
! (deferred-shape) array is
!   extern f2c::fortran_array<f2c_r8, 1> F2C_ABI_MODULE(gap_size_mod, arr);
! and f2c::fortran_array (a native-Fortran descriptor view) has NO
! f2c::size() overload — array_intrinsics_v2.h only defines
!   template<typename T, int N> f2c_integer size(const arr<T, N>&, int dim=0)
! (note: f2c::allocated() DOES have a fortran_array overload, so ALLOCATED()
! compiles while SIZE() does not).  g++ rejects the call with
! "no matching function for call to 'size(f2c::fortran_array<double, 1>&)'".
!
! Source: benchmarks/MYSTRAN/Source/UTIL/READ_L5A_UG_FOR_SUBCASE.f90
!   USE COL_VECS, ONLY : UG_COL
!   IF (SIZE(UG_COL) < NDOFG) THEN
! Prod cycle: UTIL/READ_L5A_UG_FOR_SUBCASE  Failure: BUILD_FAIL
!   error: no matching function for call to 'size(f2c::fortran_array<double, 1>&)'
subroutine check_size(n)
  use gap_size_mod, only: arr
  implicit none
  integer :: n
  if (size(arr) < n) then
    write(6, '(a)') 'FAIL'
  else
    write(6, '(a)') 'PASS'
  endif
end subroutine check_size
