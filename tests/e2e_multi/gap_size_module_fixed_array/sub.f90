! gap_size_module_fixed_array — converted subroutine that USE-imports a
! cross-file module FIXED-SIZE array ARR and applies the SIZE() inquiry
! function with an explicit DIM argument:
!   SIZE(ARR, 1) / SIZE(ARR, 2)
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1C/ELEM_TRANSFORM_LBG.f90
!   CALL MATPUT ( DUM11, SIZE(KEO_BUSH, 2), SIZE(KEO_BUSH, 1), ... )
! where KEO_BUSH(12,12) comes from MODEL_STUF.
!
! deepf2c lowers SIZE() to a free-function call f2c::size(...).  A
! cross-file fixed-size module array is declared in the generated header as
! a plain C array:
!   extern f2c_r8 F2C_ABI_MODULE(gap_size_fixed_mod, arr)[12 * 12];
! but array_intrinsics_v2.h / fortran_descriptor.h only define
!   template<typename T,int N> size(const arr<T,N>&, int)
!   template<class T,int Rank> size(const fortran_array<T,Rank>&, int)
! — neither accepts `double [144]`.  g++ rejects the call with
! "no matching function for call to 'size(double [144], int)'".
!
! Prod cycle: LK1/L1C/ELEM_TRANSFORM_LBG  Failure: BUILD_FAIL
!   error: no matching function for call to 'size(f2c_r8 [144], int)'
subroutine check_size(n)
  use gap_size_fixed_mod, only: arr
  implicit none
  integer :: n
  if (size(arr, 1) /= 12 .or. size(arr, 2) /= 12) then
    write(6, '(a)') 'FAIL'
  else
    write(6, '(a)') 'PASS'
  endif
end subroutine check_size
