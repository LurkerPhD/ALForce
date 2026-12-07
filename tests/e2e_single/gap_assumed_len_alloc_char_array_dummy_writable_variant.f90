! gap_assumed_len_alloc_char_array_dummy_writable_variant — discriminating
! variant separating the root-cause fix (bound_call.py + f2c_call_helpers.h +
! _call_slot.py) from the two rejected proxies:
!   1. Never-allocated caller array passed to forward_star / fill_star (fails
!      if only deallocate() stops zeroing elem_len, or if only one of the
!      lowering/runtime halves is fixed).
!   2. Explicit-length (len=4) and specification-length (len=n) allocatable
!      CHARACTER array dummies forwarding to assumed-length fill_star (fails
!      if bound_call.py only checks _f2c_len_ or AssumedCharacterLength).

module gap_ala_var_m
  implicit none
  character(len=5), dimension(:), allocatable :: gv_unalloc
  character(len=5), dimension(:), allocatable :: gv_unalloc2
  character(len=4), dimension(:), allocatable :: gv_const_unalloc
  character(len=6), dimension(:), allocatable :: gv_spec_unalloc
contains

  subroutine fill_star(vec)
    character(len=*), dimension(:), allocatable, intent(out) :: vec
    integer :: i
    allocate(vec(3))
    do i = 1, 3
      vec(i) = 'abcd'
    end do
  end subroutine fill_star

  subroutine forward_star(vec)
    character(len=*), dimension(:), allocatable, intent(out) :: vec
    call fill_star(vec)
  end subroutine forward_star

  subroutine forward_const(vec)
    character(len=4), dimension(:), allocatable, intent(out) :: vec
    call fill_star(vec)
  end subroutine forward_const

  subroutine forward_spec(n, vec)
    integer, intent(in) :: n
    character(len=n), dimension(:), allocatable, intent(out) :: vec
    call fill_star(vec)
  end subroutine forward_spec

  subroutine check_arr(tag, arr, exp_len, exp_val, ok)
    character(len=*), intent(in) :: tag
    character(len=*), dimension(:), intent(in) :: arr
    integer, intent(in) :: exp_len
    character(len=*), intent(in) :: exp_val
    logical, intent(inout) :: ok
    integer :: i
    print '(a,a,i1,a,i1,a,a,a)', tag, ' size=', size(arr), ' len=', len(arr(1)), ' [', arr(1), ']'
    if (size(arr) /= 3 .or. len(arr(1)) /= exp_len) then
      ok = .false.
      return
    end if
    do i = 1, 3
      if (arr(i) /= exp_val) ok = .false.
    end do
  end subroutine check_arr
end module gap_ala_var_m

program gap_assumed_len_alloc_char_array_dummy_writable_variant
  use gap_ala_var_m
  implicit none
  logical :: ok

  ok = .true.

  call forward_star(gv_unalloc)
  if (.not. allocated(gv_unalloc)) ok = .false.
  call check_arr('unalloc-fwd ', gv_unalloc, 5, 'abcd ', ok)

  call fill_star(gv_unalloc2)
  if (.not. allocated(gv_unalloc2)) ok = .false.
  call check_arr('unalloc-dir ', gv_unalloc2, 5, 'abcd ', ok)

  call forward_const(gv_const_unalloc)
  if (.not. allocated(gv_const_unalloc)) ok = .false.
  call check_arr('const-fwd   ', gv_const_unalloc, 4, 'abcd', ok)

  call forward_spec(6, gv_spec_unalloc)
  if (.not. allocated(gv_spec_unalloc)) ok = .false.
  call check_arr('spec-fwd    ', gv_spec_unalloc, 6, 'abcd  ', ok)

  if (ok) then
    print *, 'PASS'
  else
    print *, 'FAIL'
  end if
end program gap_assumed_len_alloc_char_array_dummy_writable_variant
