! gap_matmul_ptr_array_rank2 — rank-2 pointer dummy arguments passed to
! matmul() lower to rank-erased f2c::ptr_array<double>, whose to_arr()
! returns f2c::arr<double, 1>, so f2c::matmul(...) fails to compile.
!
! Source: build_dftbplus/f2c_log/baseline.log (035-dftbplus [89/373])
!   * benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/hybridxc.F90:1989-2011
!     (subroutine updateHamiltonianBlock inside addCamHamiltonianNeighbour_real):
!       real(dp), dimension(:,:), pointer, intent(in) :: pSma, pSbN, pPab
!       real(dp), dimension(:,:), pointer :: pHmn
!       pHmn => tmpHH(descM(iStart):descM(iEnd), descN(iStart):descN(iEnd))
!       pHmn(:,:) = pHmn - gammaTot * matmul(matmul(pSma, pPab), pSbn)
!   * Generated build_dftbplus/curr/cpp_candidates/src/dftbp/dftb/hybridxc.cpp:1428:
!       phmn(f2c::sec::all, f2c::sec::all) =
!           phmn - gammatot * f2c::matmul(f2c::matmul(psma, ppab), psbn);
!   * g++ error:
!       error: no matching function for call to
!         'matmul(f2c::ptr_array<double>&, f2c::ptr_array<double>&)'
!       error: no matching function for call to
!         'matmul(f2c::_ptr_to_arr_type<double>::type, f2c::_ptr_to_arr_type<double>::type)'
!
! Root cause: f2c::ptr_array<T> (src/alforce/runtime/f2c_ptr_array.h) is
!   rank-erased with _ptr_to_arr_type<T>::type = arr<T, 1> and _f2c_rank = 1.
!   The matmul fallback overload in array_intrinsics_v2.h:3097-3099 delegates
!   to f2c::matmul(a.to_arr(), b.to_arr()), passing rank-1 arrays instead of
!   rank-2 matrices.
!
! Fortran:   PASS (gfortran/ifort x i4/i8 exit 0, stdout PASS, empty stderr)
! alforce:   FAIL (BUILD_FAIL — no matching function for call to matmul on ptr_array<double>)

program gap_matmul_ptr_array_rank2
  implicit none
  real(8), target :: a(2, 2), b(2, 2), c(2, 2), h(2, 2)
  real(8), pointer :: pa(:,:), pb(:,:), pc(:,:)
  real(8) :: gamma_tot
  real(8) :: expected(2, 2)

  a = reshape([1.0d0, 3.0d0, 2.0d0, 4.0d0], [2, 2])
  b = reshape([2.0d0, 1.0d0, 0.0d0, 3.0d0], [2, 2])
  c = reshape([1.0d0, 2.0d0, -1.0d0, 1.0d0], [2, 2])
  h = reshape([10.0d0, 20.0d0, 30.0d0, 40.0d0], [2, 2])
  gamma_tot = 0.5d0

  pa => a
  pb => b
  pc => c

  call update_block(pa, pb, pc, gamma_tot, h)

  ! a * b = [4 6; 10 12]
  ! (a * b) * c = [16 2; 34 2]
  ! h - 0.5 * ((a * b) * c) = [2 29; 3 39]
  expected = reshape([2.0d0, 3.0d0, 29.0d0, 39.0d0], [2, 2])

  if (all(h == expected)) then
    print *, 'PASS'
  else
    print *, 'FAIL', h
    stop 1
  end if

contains

  subroutine update_block(psma, ppab, psbn, gamma_val, tmphh)
    real(8), dimension(:,:), pointer, intent(in) :: psma, ppab, psbn
    real(8), intent(in) :: gamma_val
    real(8), dimension(:,:), target, intent(inout) :: tmphh
    real(8), dimension(:,:), pointer :: phmn

    phmn => tmphh(1:2, 1:2)
    phmn(:,:) = phmn - gamma_val * matmul(matmul(psma, ppab), psbn)
  end subroutine update_block

end program gap_matmul_ptr_array_rank2
