! gap_slice_view_logical_or.f90
! Provenance: benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/mdftb.F90 (lines 580, 1243)
! Failure:    BUILD_FAIL — no match for 'operator||' on
!             f2c::fortran_array<f2c_l4, 2>::slice_view<1>
! Fortran:    PASS (all 4 configs: gfortran/ifort x i4/i8)
! alforce:    FAIL (BUILD_FAIL)
program gap_slice_view_logical_or
  implicit none

  type :: holder_t
    logical, allocatable :: has_onsite(:,:)
  end type holder_t

  type(holder_t) :: this
  logical :: any_ff, any_tf, any_ft, any_tt
  integer :: n_ok

  allocate(this%has_onsite(2, 3))
  this%has_onsite(1, 1) = .false.
  this%has_onsite(2, 1) = .false.
  this%has_onsite(1, 2) = .true.
  this%has_onsite(2, 2) = .false.
  this%has_onsite(1, 3) = .false.
  this%has_onsite(2, 3) = .true.

  any_ff = .not. any(this%has_onsite(:, 1) .or. this%has_onsite(:, 1))
  any_tf = any(this%has_onsite(:, 2) .or. this%has_onsite(:, 1))
  any_ft = any(this%has_onsite(:, 1) .or. this%has_onsite(:, 3))
  any_tt = any(this%has_onsite(:, 2) .or. this%has_onsite(:, 3))

  n_ok = 0
  if (any_ff) n_ok = n_ok + 1
  if (any_tf) n_ok = n_ok + 1
  if (any_ft) n_ok = n_ok + 1
  if (any_tt) n_ok = n_ok + 1

  if (n_ok == 4) then
    print *, 'PASS', any_ff, any_tf, any_ft, any_tt
  else
    print *, 'FAIL', any_ff, any_tf, any_ft, any_tt
    stop 1
  end if
end program gap_slice_view_logical_or
