! gap_vector_subscript_ptr_array_rank2 — rank-2 pointer array indexed with a
! vector subscript lowers to rank-erased f2c::ptr_array<double> (whose static
! _f2c_rank is 1), so f2c::vector_subscript candidate 5 rejects sizeof...(Sel)==2.
!
! Source: build_dftbplus/f2c_log/baseline.log (035-dftbplus [140/372])
!   * benchmark/035-dftbplus/dftbplus/src/dftbp/dftbplus/parser.F90:6477-6520
!     (subroutine readInitialVelocitiesNAMD):
!       real(dp), pointer :: tmpVelocities(:,:)
!       allocate(tmpVelocities(3, nVelocities))
!       ...
!       allocate(input%initialVelocities(3, input%nMovedAtom))
!       input%initialVelocities(:,:) = tmpVelocities(:, input%indMovedAtom(:))
!   * Generated build_dftbplus/curr/cpp_candidates/src/dftbp/dftbplus/parser.cpp:8449:
!       input.initialvelocities(f2c::sec::all, f2c::sec::all) =
!           f2c::vector_subscript(tmpvelocities,
!               f2c::index_range(1, static_cast<int>(f2c::ubound<f2c_i4>(tmpvelocities, 1))),
!               input.indmovedatom(f2c::sec::all));
!   * g++ error:
!       error: no matching function for call to
!         'vector_subscript(f2c::ptr_array<double>&, f2c::arr<int, 1>,
!          std::enable_if_t<true, f2c::fortran_array<int, 1>::slice_view<1> >)'
!       runtime/array_v2.h:5603:72: error: no type named 'type' in
!         'struct std::enable_if<false, int>'
!
! Root cause: f2c::ptr_array<T> (src/alforce/runtime/f2c_ptr_array.h:846) is
!   rank-erased with static constexpr int _f2c_rank = 1, while
!   f2c::vector_subscript candidate 5 (src/alforce/runtime/array_v2.h:5599-5604)
!   requires sizeof...(Sel) == std::decay_t<A>::_f2c_rank.
!   (Compare readInitialVelocities in parser.F90:1059, where allocatable
!    tmpVelocities(:,:) lowers to f2c::array<f2c_r8, 2, f2c::abi> with _f2c_rank == 2.)
!
! Fortran:   PASS (gfortran/ifort x i4/i8 exit 0, stdout PASS, empty stderr)
! alforce:   FAIL (BUILD_FAIL — no matching function for call to vector_subscript)

program gap_vector_subscript_ptr_array_rank2
  implicit none
  integer, parameter :: dp = kind(1.0d0)

  type :: t_input
    integer, allocatable :: ind_moved(:)
    real(dp), allocatable :: initial_velocities(:,:)
  end type t_input

  type(t_input) :: inp
  real(dp), pointer :: tmp_velocities(:,:)
  integer :: i, j, n_vel, n_moved
  real(dp) :: expected(3, 2)

  n_vel = 4
  n_moved = 2

  allocate(inp%ind_moved(n_moved))
  inp%ind_moved = [4, 2]

  allocate(tmp_velocities(3, n_vel))
  do j = 1, n_vel
    do i = 1, 3
      tmp_velocities(i, j) = real(10 * j + i, dp)
    end do
  end do

  allocate(inp%initial_velocities(3, n_moved))
  inp%initial_velocities(:,:) = tmp_velocities(:, inp%ind_moved(:))

  expected(:, 1) = [41.0_dp, 42.0_dp, 43.0_dp]
  expected(:, 2) = [21.0_dp, 22.0_dp, 23.0_dp]

  if (all(abs(inp%initial_velocities - expected) < 1.0e-12_dp)) then
    write(*, '(A)') 'PASS'
  else
    write(*, '(A)') 'FAIL'
    write(*, '(6F8.1)') inp%initial_velocities
    stop 1
  end if

  deallocate(tmp_velocities)
  deallocate(inp%initial_velocities)
  deallocate(inp%ind_moved)
end program gap_vector_subscript_ptr_array_rank2
