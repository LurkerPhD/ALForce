! gap_array_pow_array.f90 — Source: benchmark/028-tblite/tblite/src/tblite/scf/iterator.f90:427
! Production failure: BUILD_FAIL in src/tblite/scf/iterator.cpp:774
!   no matching function for call to 'pow(f2c::array<double, 1, f2c::abi>&, f2c::array<double, 1, f2c::abi>&)'
!   no matching function for call to 'pow(f2c::arr<double, 1>, f2c::arr<double, 1>)'
!   no matching function for call to 'pow(double, f2c::arr<double, 1>)' (array_intrinsics_v2.h:4884)
! Root cause: f2c::pow in src/alforce/runtime/array_intrinsics_v2.h only provides
!   array-scalar overloads (and _pow_scalar_t is not constrained to scalar U);
!   element-wise array ** array has no matching overload for either
!   fortran_array descriptors or owning f2c::arr expressions.
! Fortran:   PASS (all 4 configs)
! alforce:   BUILD_FAIL
program gap_array_pow_array
   implicit none
   integer, parameter :: dp = kind(1.0d0)
   real(dp) :: occ(3), kt, s, ref
   integer :: i

   occ = [0.25_dp, 0.5_dp, 0.75_dp]
   kt = 0.01_dp
   call get_electronic_entropy(occ, kt, s)

   ref = 0.0_dp
   do i = 1, size(occ)
      ref = ref + log(occ(i) ** occ(i) * (1.0_dp - occ(i)) ** (1.0_dp - occ(i)))
   end do
   ref = ref * kt

   if (abs(s - ref) < 1.0e-12_dp) then
      print *, 'PASS'
   else
      print *, 'FAIL', s, ref
      stop 1
   end if
contains
   subroutine get_electronic_entropy(occ, kt, s)
      real(dp), intent(in) :: occ(:)
      real(dp), intent(in) :: kt
      real(dp), intent(out) :: s

      s = sum(log(occ ** occ * (1 - occ) ** (1 - occ))) * kt
   end subroutine get_electronic_entropy
end program gap_array_pow_array
