! Passing a scalar `LOGICAL, ALLOCATABLE, INTENT(IN)` dummy variable as an
! actual argument to a non-allocatable `LOGICAL, INTENT(IN)` dummy.
! Because an `ALLOCATABLE, INTENT(IN)` scalar is non-definable,
! `_materialize_non_definable_actual` wraps the descriptor in
! `static_cast<f2c_l4>(f2c::as_logical(data))` (inline scalar value), while
! `_adapt_fortran_abi_arg` still treats `eff_actual_is_descriptor` as true and
! wraps it in `f2c::target_object(...)`, causing a C++ compile error:
!   error: no matching function for call to 'target_object(f2c_l4)'
! Reproduces openfast ModReg.f90 (PackAlloc_L1 -> Pack_L1) baseline BUILD_FAIL.
module gap_alloc_in_logical_mod
  implicit none
  interface record_flag
    module procedure record_flag_scalar
  end interface record_flag
contains
  subroutine record_flag_scalar(val, out_code)
    logical, intent(in) :: val
    integer, intent(out) :: out_code
    if (val) then
      out_code = 1
    else
      out_code = 0
    end if
  end subroutine record_flag_scalar

  subroutine forward_alloc_logical(data, out_code)
    logical, allocatable, intent(in) :: data
    integer, intent(out) :: out_code
    if (.not. allocated(data)) then
      out_code = -1
      return
    end if
    call record_flag(data, out_code)
  end subroutine forward_alloc_logical
end module gap_alloc_in_logical_mod

program gap_alloc_intent_in_logical_scalar_arg
  use gap_alloc_in_logical_mod
  implicit none
  logical, allocatable :: flag
  integer :: c_unalloc, c_true, c_false

  call forward_alloc_logical(flag, c_unalloc)

  allocate(flag)
  flag = .true.
  call forward_alloc_logical(flag, c_true)

  flag = .false.
  call forward_alloc_logical(flag, c_false)
  deallocate(flag)

  print '(I2,1X,I2,1X,I2)', c_unalloc, c_true, c_false
  if (c_unalloc == -1 .and. c_true == 1 .and. c_false == 0) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_alloc_intent_in_logical_scalar_arg
