! gap_cond_kind_component_emit_blowup_variant.F90
! Discriminating variant for test_gap_cond_kind_component_emit_blowup.
! Exercises four axes that proxy fixes fail on:
!   1. 10-term chained component addition with value verification (including
!      non-truncation of default INT32 values: 100000 + 100000 == 200000).
!   2. 4-term size(me%w, d_ip, kind=ip) product across orthogonal wp x ip kinds.
!   3. Deeply nested guarded intrinsic calls int(int(...)) (fails proxies that
!      only fix _maybe_narrow_int_result without threading active_guard into
!      IntrinsicCallPlan / _expr_call).
!   4. Chained unary negation -(-(-(-(-(-me%a))))) (fails proxies that only fix
!      BinaryOp without fixing UnaryOp).

module gap_ck_blowup_kinds_m
  use, intrinsic :: iso_fortran_env
  implicit none
#ifdef REAL32
  integer, parameter :: wp = real32
#elif REAL64
  integer, parameter :: wp = real64
#elif REAL128
  integer, parameter :: wp = real128
#else
  integer, parameter :: wp = real64
#endif
#ifdef INT8
  integer, parameter :: ip = int8
#elif INT16
  integer, parameter :: ip = int16
#elif INT32
  integer, parameter :: ip = int32
#elif INT64
  integer, parameter :: ip = int64
#else
  integer, parameter :: ip = int32
#endif
end module gap_ck_blowup_kinds_m

module gap_ck_blowup_ops_m
  use gap_ck_blowup_kinds_m
  implicit none

  type :: box_t
    integer(ip) :: a = 1_ip
    real(wp), allocatable :: w(:,:,:,:)
  end type box_t

contains

  pure function sum10(me) result(s)
    type(box_t), intent(in) :: me
    integer(ip) :: s
    s = me%a + me%a + me%a + me%a + me%a + me%a + me%a + me%a + me%a + me%a
  end function sum10

  pure function prod4_size(me) result(s)
    type(box_t), intent(in) :: me
    integer(ip) :: s
    s = 0_ip
    if (allocated(me%w)) then
      s = size(me%w, 1_ip, kind=ip) * size(me%w, 2_ip, kind=ip) * &
          size(me%w, 3_ip, kind=ip) * size(me%w, 4_ip, kind=ip)
    end if
  end function prod4_size

  pure function nested_int_kind(me) result(r)
    type(box_t), intent(in) :: me
    integer(ip) :: r
    r = int(int(int(int(int(me%a, kind=ip), kind=ip), kind=ip), kind=ip), kind=ip)
  end function nested_int_kind

  pure function neg6(me) result(r)
    type(box_t), intent(in) :: me
    integer(ip) :: r
    r = -(-(-(-(-(-me%a)))))
  end function neg6

end module gap_ck_blowup_ops_m

program gap_cond_kind_component_emit_blowup_variant
  use gap_ck_blowup_kinds_m
  use gap_ck_blowup_ops_m
  implicit none
  type(box_t) :: b, b_big
  integer(ip) :: s10, p4, ni, n6, big_sum
  logical :: ok

  allocate(b%w(2, 3, 4, 5))
  b%w = 0.0_wp

  s10 = sum10(b)
  p4 = prod4_size(b)
  ni = nested_int_kind(b)
  n6 = neg6(b)

  b_big%a = 20000_ip
  big_sum = sum10(b_big)

  ok = (s10 == 10_ip) .and. (p4 == 120_ip) .and. (ni == 1_ip) .and. &
       (n6 == 1_ip) .and. (big_sum == 200000_ip)

  if (ok) then
    print *, 'PASS'
  else
    print *, 'FAIL', s10, p4, ni, n6, big_sum
    stop 1
  end if
end program gap_cond_kind_component_emit_blowup_variant
