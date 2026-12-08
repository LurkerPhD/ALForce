! gap_tbp_array_section_assumed_shape.f90
! Source: benchmark/026-bspline-fortran/bspline-fortran/test/bspline_multi_output_test.f90
!         (lines 135, 188, 869, 907: s1(j)%initialize(..., fcn(:,j), ...),
!          sm2%initialize_from_coefficients(..., bcoef(:,1:0), ...),
!          s1%initialize(..., fcn(:,1:1), ...))
! Production cycle: baseline (full_cpp_sweep round 1)  Failure: BUILD_FAIL
! Fortran:   PASS (compiles and runs under gfortran/ifort x i4/i8)
! alforce:   FAIL (BUILD_FAIL: cannot bind non-const lvalue reference of type
!            slice_view<N>& / arrs_section<T,N>& to an rvalue)
!
! Root cause:
!   src/alforce/passes/_op_plan_overrides.py hardcodes actual_is_section=False
!   (and actual_is_noncontiguous=False) when building ArgumentPlan for
!   type-bound procedure call overrides. For a definable array passed as an
!   array section to an assumed-shape dummy, src/alforce/lowering/_call_slot.py
!   emits `auto &_f2c_arg_N_array = arr(f2c::sec::all, ...)` which fails to
!   bind a non-const lvalue reference to the prvalue slice_view / arrs_section.

module tbp_sec_mod
  implicit none

  type :: holder_t
    real :: total = 0.0
    integer :: n1 = -1
    integer :: n2 = -1
  contains
    procedure :: load_1d
    procedure :: load_2d
    generic :: load => load_1d, load_2d
    procedure :: scale_1d
  end type holder_t

contains

  subroutine load_1d(me, vals)
    class(holder_t), intent(inout) :: me
    real, intent(in) :: vals(:)
    me%total = sum(vals)
    me%n1 = size(vals)
    me%n2 = 0
  end subroutine load_1d

  subroutine load_2d(me, vals)
    class(holder_t), intent(inout) :: me
    real, intent(in) :: vals(:,:)
    me%total = sum(vals)
    me%n1 = size(vals, 1)
    me%n2 = size(vals, 2)
  end subroutine load_2d

  subroutine scale_1d(me, vals)
    class(holder_t), intent(inout) :: me
    real, intent(inout) :: vals(:)
    vals = vals * 2.0
    me%total = sum(vals)
    me%n1 = size(vals)
    me%n2 = 0
  end subroutine scale_1d

end module tbp_sec_mod

program gap_tbp_array_section_assumed_shape
  use tbp_sec_mod
  implicit none

  type(holder_t) :: h
  real, allocatable :: alloc_a(:,:)
  real :: fixed_a(3, 2)
  logical :: ok

  ok = .true.

  allocate(alloc_a(3, 2))
  alloc_a = reshape([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], [3, 2])
  fixed_a = reshape([10.0, 20.0, 30.0, 40.0, 50.0, 60.0], [3, 2])

  ! 1. Allocatable 2D column slice -> 1D assumed-shape via generic TBP
  call h%load(alloc_a(:, 2))
  if (h%n1 /= 3 .or. abs(h%total - 15.0) > 1.0e-5) ok = .false.

  ! 2. Allocatable 2D empty range slice -> 2D assumed-shape via generic TBP
  call h%load(alloc_a(:, 1:0))
  if (h%n1 /= 3 .or. h%n2 /= 0 .or. abs(h%total - 0.0) > 1.0e-5) ok = .false.

  ! 3. Explicit-shape 2D column slice -> 1D assumed-shape via generic TBP
  call h%load(fixed_a(:, 1))
  if (h%n1 /= 3 .or. abs(h%total - 60.0) > 1.0e-5) ok = .false.

  ! 4. Explicit-shape 2D subrange slice -> 2D assumed-shape via generic TBP
  call h%load(fixed_a(:, 1:1))
  if (h%n1 /= 3 .or. h%n2 /= 1 .or. abs(h%total - 60.0) > 1.0e-5) ok = .false.

  ! 5. Non-contiguous row slice -> intent(inout) 1D assumed-shape write-back
  call h%scale_1d(alloc_a(2, :))
  if (h%n1 /= 2 .or. abs(h%total - 14.0) > 1.0e-5) ok = .false.
  if (abs(alloc_a(2, 1) - 4.0) > 1.0e-5 .or. abs(alloc_a(2, 2) - 10.0) > 1.0e-5) ok = .false.
  if (abs(alloc_a(1, 1) - 1.0) > 1.0e-5 .or. abs(alloc_a(3, 2) - 6.0) > 1.0e-5) ok = .false.

  if (ok) then
    print *, 'PASS'
  else
    print *, 'FAIL'
  end if
end program gap_tbp_array_section_assumed_shape
