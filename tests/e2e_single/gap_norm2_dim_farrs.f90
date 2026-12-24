! gap_norm2_dim_farrs.f90
! Provenance: benchmark/035-dftbplus/dftbplus/app/waveplot/waveplot.F90:137
!             (write(env%stdOut, "(2X,3(F0.5,1X))") 1.0_dp / norm2(wp%loc%gridVec, dim=1))
! Failure:    BUILD_FAIL — no matching function for call to
!             'norm2(f2c::array<double, 2, f2c::ext<3, 3, 1, 1>, f2c::own>&, int)'
! Root cause: Fixed-shape derived-type array components are emitted as
!             f2c::array<T, Rank, f2c::ext<...>, f2c::own> (alias f2c::farrs<...>).
!             In src/alforce/runtime/array_intrinsics_v2.h, DIM-less norm2(a)
!             accepts any array_operand<A>, but the 2-arg DIM form norm2(a, dim)
!             only has overloads for const arr<T, N>&, const fortran_array<T, Rank>&,
!             and _is_ew_expr, with no overload for farrs<...>.
! Fortran:    PASS (all 4 configs: gfortran/ifort x i4/i8)
! alforce:    FAIL (BUILD_FAIL)
program gap_norm2_dim_farrs
  implicit none
  type :: grid_t
    real(8) :: vec(3, 3)
  end type grid_t

  type(grid_t) :: g
  real(8) :: n(3)
  real(8) :: inv(3)
  real(8) :: expected(3)
  real(8) :: expected_inv(3)

  ! Columns: (3,4,0) -> 5, (0,5,12) -> 13, (8,15,0) -> 17
  g%vec(:, 1) = [3.0d0, 4.0d0, 0.0d0]
  g%vec(:, 2) = [0.0d0, 5.0d0, 12.0d0]
  g%vec(:, 3) = [8.0d0, 15.0d0, 0.0d0]

  expected = [5.0d0, 13.0d0, 17.0d0]
  expected_inv = 1.0d0 / expected

  n = norm2(g%vec, dim=1)
  inv = 1.0d0 / norm2(g%vec, dim=1)

  if (all(abs(n - expected) < 1.0d-12) .and. &
      all(abs(inv - expected_inv) < 1.0d-12)) then
    print '(A,3(1X,F6.2))', 'PASS', n
  else
    print '(A,3(1X,F10.5))', 'FAIL', n
    stop 1
  end if
end program gap_norm2_dim_farrs
