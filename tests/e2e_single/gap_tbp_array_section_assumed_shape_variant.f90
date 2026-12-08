! gap_tbp_array_section_assumed_shape_variant.f90
! Discriminating variant test for gap_tbp_array_section_assumed_shape.
!
! Discriminates against:
!   Proxy A: changing `auto&` -> `auto` in _call_slot.py without fixing
!            ArgumentPlan in _op_plan_overrides.py.
!   Proxy B: setting only actual_is_section in _op_plan_overrides.py while
!            leaving actual_is_noncontiguous=False, suffix_copyback=(),
!            actual_is_substring=False, and a_shape unextracted.
!   Also pins strided assumed-shape descriptor reductions (sum, product,
!   maxval, minval, maxloc, minloc, dot_product) inside TBP calls.

module tbp_sec_var_mod
  implicit none

  type :: box_t
    real :: mat(3, 2)
  end type box_t

  type :: worker_t
    real :: total = 0.0
    real :: prod = 0.0
    real :: hi = 0.0
    real :: lo = 0.0
    real :: dotv = 0.0
    integer :: imax = 0
    integer :: imin = 0
  contains
    procedure :: scale_explicit_1d
    procedure :: forward_assumed_to_explicit
    procedure :: sum_assumed_1d
    procedure :: scale_assumed_1d
    procedure :: stats_assumed_1d
    procedure :: rewrite_substr
  end type worker_t

contains

  subroutine scale_explicit_1d(me, vals, n)
    class(worker_t), intent(inout) :: me
    integer, intent(in) :: n
    real, intent(inout) :: vals(n)
    integer :: i
    me%total = 0.0
    do i = 1, n
      vals(i) = vals(i) * 3.0
      me%total = me%total + vals(i)
    end do
  end subroutine scale_explicit_1d

  subroutine forward_assumed_to_explicit(me, x)
    class(worker_t), intent(inout) :: me
    real, intent(inout) :: x(:)
    call me%scale_explicit_1d(x, size(x))
  end subroutine forward_assumed_to_explicit

  subroutine sum_assumed_1d(me, vals)
    class(worker_t), intent(inout) :: me
    real, intent(in) :: vals(:)
    me%total = sum(vals)
  end subroutine sum_assumed_1d

  subroutine scale_assumed_1d(me, vals)
    class(worker_t), intent(inout) :: me
    real, intent(inout) :: vals(:)
    vals = vals * 2.0
    me%total = sum(vals)
  end subroutine scale_assumed_1d

  subroutine stats_assumed_1d(me, vals, weights)
    class(worker_t), intent(inout) :: me
    real, intent(in) :: vals(:), weights(:)
    integer :: loc_max(1), loc_min(1)
    me%total = sum(vals)
    me%prod = product(vals)
    me%hi = maxval(vals)
    me%lo = minval(vals)
    loc_max = maxloc(vals)
    loc_min = minloc(vals)
    me%imax = loc_max(1)
    me%imin = loc_min(1)
    me%dotv = dot_product(vals, weights)
  end subroutine stats_assumed_1d

  subroutine rewrite_substr(me, txt)
    class(worker_t), intent(inout) :: me
    character(len=*), intent(inout) :: txt
    me%imax = len(txt)
    txt = 'XYZ'
  end subroutine rewrite_substr

end module tbp_sec_var_mod

program gap_tbp_array_section_assumed_shape_variant
  use tbp_sec_var_mod
  implicit none

  type(worker_t) :: w
  type(box_t) :: box
  real, allocatable :: alloc_a(:,:)
  real :: fixed_a(3, 2)
  character(len=6) :: s
  logical :: ok

  ok = .true.

  allocate(alloc_a(3, 2))
  alloc_a = reshape([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], [3, 2])
  fixed_a = reshape([10.0, 20.0, 30.0, 40.0, 50.0, 60.0], [3, 2])
  box%mat = reshape([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], [3, 2])

  ! 1. Non-contiguous row slice of allocatable 2D -> explicit-shape intent(inout) TBP
  call w%scale_explicit_1d(alloc_a(2, :), 2)
  if (abs(w%total - 21.0) > 1.0e-5) ok = .false.
  if (abs(alloc_a(2, 1) - 6.0) > 1.0e-5 .or. abs(alloc_a(2, 2) - 15.0) > 1.0e-5) ok = .false.
  if (abs(alloc_a(1, 1) - 1.0) > 1.0e-5 .or. abs(alloc_a(3, 2) - 6.0) > 1.0e-5) ok = .false.

  ! 2. Non-contiguous row slice of explicit-shape 2D -> explicit-shape intent(inout) TBP
  call w%scale_explicit_1d(fixed_a(2, :), 2)
  if (abs(w%total - 210.0) > 1.0e-4) ok = .false.
  if (abs(fixed_a(2, 1) - 60.0) > 1.0e-4 .or. abs(fixed_a(2, 2) - 150.0) > 1.0e-4) ok = .false.
  if (abs(fixed_a(1, 1) - 10.0) > 1.0e-4 .or. abs(fixed_a(3, 2) - 60.0) > 1.0e-4) ok = .false.

  ! 3. Assumed-shape dummy forwarded to explicit-shape intent(inout) TBP
  call w%forward_assumed_to_explicit(alloc_a(2, :))
  if (abs(w%total - 63.0) > 1.0e-4) ok = .false.
  if (abs(alloc_a(2, 1) - 18.0) > 1.0e-4 .or. abs(alloc_a(2, 2) - 45.0) > 1.0e-4) ok = .false.

  ! 4. Derived-type component array section (MemberArrayRef)
  call w%sum_assumed_1d(box%mat(:, 2))
  if (abs(w%total - 15.0) > 1.0e-5) ok = .false.
  call w%scale_assumed_1d(box%mat(2, :))
  if (abs(w%total - 14.0) > 1.0e-5) ok = .false.
  if (abs(box%mat(2, 1) - 4.0) > 1.0e-5 .or. abs(box%mat(2, 2) - 10.0) > 1.0e-5) ok = .false.
  call w%scale_explicit_1d(box%mat(2, :), 2)
  if (abs(w%total - 42.0) > 1.0e-5) ok = .false.
  if (abs(box%mat(2, 1) - 12.0) > 1.0e-5 .or. abs(box%mat(2, 2) - 30.0) > 1.0e-5) ok = .false.

  ! 5. Character substring -> intent(inout) TBP dummy
  s = 'abcdef'
  call w%rewrite_substr(s(2:4))
  if (w%imax /= 3 .or. s /= 'aXYZef') ok = .false.

  ! 6. Strided assumed-shape reductions inside TBP
  alloc_a = reshape([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], [3, 2])
  call w%stats_assumed_1d(alloc_a(2, :), alloc_a(1, :))
  if (abs(w%total - 7.0) > 1.0e-5) ok = .false.
  if (abs(w%prod - 10.0) > 1.0e-5) ok = .false.
  if (abs(w%hi - 5.0) > 1.0e-5 .or. abs(w%lo - 2.0) > 1.0e-5) ok = .false.
  if (w%imax /= 2 .or. w%imin /= 1) ok = .false.
  if (abs(w%dotv - 22.0) > 1.0e-5) ok = .false.

  if (ok) then
    print *, 'PASS'
  else
    print *, 'FAIL'
  end if
end program gap_tbp_array_section_assumed_shape_variant
