! gap_slice_view_complex_binop_trunc
! Source: benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/spinorbit.F90
!   (getDualSpinOrbitEnergy, lines 241-250:
!    `tmpBlock(1:nOrbSp, 1:nOrbSp) = qBlockSkew(1:nOrbSp, 1:nOrbSp, iAt, 3) &
!         - imag * qBlockSkew(1:nOrbSp, 1:nOrbSp, iAt, 2)`
!    `Eatom(iAt) = Eatom(iAt) - real(sum(transpose(tmpBlock) * &
!         (imag * speciesL(:,:,1,iSp) + speciesL(:,:,2,iSp))))`)
! Production cycle: src/dftbp/dftb/spinorbit.f90 (build_dftbplus/bisect_logs/172.log)
!   Failure: app/dftb+/onsite/Au13pSIC mermin_energy mismatch (4.124277516648 H)
!   (`Energy L.S`: ref -13.2592780944 H vs curr -9.1350005778 H;
!    first atom eatom(1): ref -0.9548074212599338 vs curr -0.6532270916648920)
! Fortran:   passes (all 4 configs gfortran/ifort x i4/i8 exit 0, empty stderr, prints PASS)
! alforce:   fails (runtime wrong value / DIFF on all 9 assertions)
!
! Root cause: `f2c::fortran_array<T, Rank>::slice_view<R>::_arr_binop` and all
! 8 mixed `+`/`-`/`*`/`/` friend overloads in
! `src/alforce/runtime/fortran_descriptor.h` (lines 2641-2718) hard-code the
! return type to `arr<T, R>` and cast the other operand via `static_cast<T>()`.
! When a real(8) descriptor slice (`slice_view<2>` of `fortran_array<double, 4>`)
! is combined with a complex(8) `arr<f2c_c16, 2>`, `static_cast<double>(f2c_c16)`
! invokes `f2c_c16::operator f2c_r8() const { return r; }`
! (`src/alforce/runtime/common.h:376`), silently dropping the imaginary part.
! In `getDualSpinOrbitEnergy`, both `qBlockSkew(:,:,iAt,3) - imag * qBlockSkew(:,:,iAt,2)`
! and `imag * speciesL(:,:,1,iSp) + speciesL(:,:,2,iSp)` lose their imaginary
! component (the entire `Lx.Sx` contribution), and `transpose(tmpBlock) * speciesL`
! likewise truncates complex operands against a real `slice_view`.
program gap_slice_view_complex_binop_trunc
  implicit none
  integer, parameter :: dp = kind(1.0d0)
  real(dp) :: q(2, 2, 1, 4)
  real(dp) :: sl(2, 2, 3, 1)
  real(dp) :: denom(2, 2)
  integer :: nfail

  interface
    subroutine check_ops(qb, sp, d, nf)
      integer, parameter :: dp = kind(1.0d0)
      real(dp), intent(in) :: qb(:,:,:,:), sp(:,:,:,:), d(:,:)
      integer, intent(inout) :: nf
    end subroutine check_ops
  end interface

  q = 0.0_dp
  q(1, 2, 1, 2) = 3.0_dp
  q(2, 1, 1, 2) = -3.0_dp
  q(1, 2, 1, 3) = 5.0_dp
  q(2, 1, 1, 3) = -5.0_dp
  q(1, 2, 1, 4) = 7.0_dp
  q(2, 1, 1, 4) = -7.0_dp

  sl = 0.0_dp
  sl(1, 2, 1, 1) = 2.0_dp
  sl(2, 1, 1, 1) = -2.0_dp
  sl(1, 2, 2, 1) = 4.0_dp
  sl(2, 1, 2, 1) = -4.0_dp
  sl(1, 2, 3, 1) = 6.0_dp
  sl(2, 1, 3, 1) = -6.0_dp

  denom = 2.0_dp
  nfail = 0
  call check_ops(q, sl, denom, nfail)
  if (nfail /= 0) then
    print *, 'FAIL count=', nfail
    stop 1
  end if
  print *, 'PASS'
end program gap_slice_view_complex_binop_trunc

subroutine check_ops(qb, sp, d, nf)
  implicit none
  integer, parameter :: dp = kind(1.0d0)
  complex(dp), parameter :: imag = (0.0_dp, 1.0_dp)
  real(dp), intent(in) :: qb(:,:,:,:), sp(:,:,:,:), d(:,:)
  integer, intent(inout) :: nf
  complex(dp) :: tmp(2, 2), c_arr(2, 2), got(2, 2), expv(2, 2), num(2, 2)
  real(dp) :: energy, exp_energy

  ! Forward subtraction: slice_view<real> - arr<complex>
  tmp(1:2, 1:2) = qb(1:2, 1:2, 1, 3) - imag * qb(1:2, 1:2, 1, 2)
  expv = cmplx(qb(1:2, 1:2, 1, 3), -qb(1:2, 1:2, 1, 2), dp)
  call check_mat('sub_fwd', tmp, expv, nf)

  ! Reversed addition: arr<complex> + slice_view<real>
  c_arr = imag * sp(:, :, 1, 1) + sp(:, :, 2, 1)
  expv = cmplx(sp(:, :, 2, 1), sp(:, :, 1, 1), dp)
  call check_mat('add_rev', c_arr, expv, nf)

  ! Forward addition: slice_view<real> + arr<complex>
  got = sp(:, :, 2, 1) + imag * sp(:, :, 1, 1)
  call check_mat('add_fwd', got, expv, nf)

  ! Reversed subtraction: arr<complex> - slice_view<real>
  got = imag * qb(1:2, 1:2, 1, 2) - qb(1:2, 1:2, 1, 3)
  expv = cmplx(-qb(1:2, 1:2, 1, 3), qb(1:2, 1:2, 1, 2), dp)
  call check_mat('sub_rev', got, expv, nf)

  ! Forward and reversed multiplication: slice_view<real> * arr<complex>
  c_arr = cmplx(2.0_dp, 3.0_dp, dp)
  got = qb(1:2, 1:2, 1, 4) * c_arr
  expv = cmplx(2.0_dp * qb(1:2, 1:2, 1, 4), 3.0_dp * qb(1:2, 1:2, 1, 4), dp)
  call check_mat('mul_fwd', got, expv, nf)

  got = c_arr * qb(1:2, 1:2, 1, 4)
  call check_mat('mul_rev', got, expv, nf)

  ! Forward division: slice_view<real> / arr<complex>
  c_arr = cmplx(1.0_dp, 1.0_dp, dp)
  got = qb(1:2, 1:2, 1, 4) / c_arr
  expv = cmplx(0.5_dp * qb(1:2, 1:2, 1, 4), -0.5_dp * qb(1:2, 1:2, 1, 4), dp)
  call check_mat('div_fwd', got, expv, nf)

  ! Reversed division: arr<complex> / slice_view<real>
  num = cmplx(4.0_dp, 6.0_dp, dp)
  got = num / d(:, :)
  expv = cmplx(2.0_dp, 3.0_dp, dp)
  call check_mat('div_rev', got, expv, nf)

  ! Combined dual spin-orbit energy expression matching getDualSpinOrbitEnergy
  tmp = qb(1:2, 1:2, 1, 3) - imag * qb(1:2, 1:2, 1, 2)
  energy = -real(sum(transpose(tmp) * (imag * sp(:, :, 1, 1) + sp(:, :, 2, 1))), dp)
  ! (5-3i)*(-4-2i) = -26+2i, sum over (1,2) and (2,1) is 2*(-26) = -52 -> -(-52) = 52
  exp_energy = 52.0_dp
  if (abs(energy - exp_energy) > 1.0d-12) then
    print *, 'FAIL energy got=', energy, ' exp=', exp_energy
    nf = nf + 1
  else
    print *, 'OK energy=', energy
  end if
end subroutine check_ops

subroutine check_mat(label, got, expv, nf)
  implicit none
  integer, parameter :: dp = kind(1.0d0)
  character(*), intent(in) :: label
  complex(dp), intent(in) :: got(2, 2), expv(2, 2)
  integer, intent(inout) :: nf
  if (maxval(abs(got - expv)) > 1.0d-12) then
    print *, 'FAIL ', label, ' got=', got(1, 2), ' exp=', expv(1, 2)
    nf = nf + 1
  else
    print *, 'OK ', label, got(1, 2)
  end if
end subroutine check_mat
