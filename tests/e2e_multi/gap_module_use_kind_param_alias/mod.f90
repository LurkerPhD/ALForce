! gap_module_use_kind_param_alias — converted module defining a kind
! parameter and a mutable module variable, both USE-imported by the
! converted subroutine.
!
! LONG is a C++ keyword, so an unbound USE import of the kind parameter was
! re-declared as a dangling unit-local `f2c_integer long_ = {0};` by
! _add_unit_safe_name_decls (lower_to_cppir), and INTEGER(LONG) with LONG=8
! silently degraded to a 4-byte integer — 2_8**40 then overflowed and the
! generated C++ printed garbage.
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1U/MKCARD.f90
!   USE PENTIUM_II_KIND, ONLY : BYTE, LONG
!   INTEGER(LONG) :: I
! Prod cycle: L1U/MKCARD  Failure: wrong code — `f2c_integer long_ = {0};`
!   dangling declaration + INTEGER(LONG) not reflected in the types.
!
! Expected generated sub.cpp:
!   auto &counter = F2C_ABI_MODULE(gap_kk_mod, counter);
!   f2c_i8 i = {0};
!   i = f2c::pow(f2c_i8(2), 40);
module gap_kk_mod
  implicit none
  integer, parameter :: long = 8
  integer :: counter = 0
end module gap_kk_mod
