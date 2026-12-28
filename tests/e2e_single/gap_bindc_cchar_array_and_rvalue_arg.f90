! gap_bindc_cchar_array_and_rvalue_arg
!
! Reproduces two BIND(C) call-site lowering failures from openfast WaveTank.f90:
!   1. Passing a local explicit-shape character(kind=c_char) array
!      (`f2c::array<f2c::fstring<1>>`) to a BIND(C) dummy `character(kind=c_char) :: s(N)`
!      (`char*`) emits `arr.data()` (`f2c::fstring<1>*`), failing with
!      `cannot convert 'f2c::fstring<1>*' to 'char*'`.
!   2. Passing non-definable scalar expressions (e.g. `1_c_int`, `int(n, c_int)`)
!      to a BIND(C) non-VALUE scalar dummy (`const f2c_i4*`) skips lvalue
!      materialization and emits `&(static_cast<f2c_i4>(...))`, failing with
!      `lvalue required as unary '&' operand`.

module gap_bindc_callee_m
  use, intrinsic :: iso_c_binding, only: c_char, c_int, c_null_char
  implicit none
contains
  subroutine c_worker(flag_c, count_c, in_str_c, out_str_c, status_c) &
      bind(C, name='gap_bindc_c_worker')
    integer(c_int), intent(in) :: flag_c
    integer(c_int), intent(in) :: count_c
    character(kind=c_char), intent(in) :: in_str_c(16)
    character(kind=c_char), intent(out) :: out_str_c(16)
    integer(c_int), intent(out) :: status_c
    integer :: i

    out_str_c = c_null_char
    do i = 1, 16
      if (in_str_c(i) == c_null_char) exit
      out_str_c(i) = in_str_c(i)
    end do
    status_c = flag_c * 100_c_int + count_c
  end subroutine c_worker
end module gap_bindc_callee_m

program gap_bindc_cchar_array_and_rvalue_arg
  use, intrinsic :: iso_c_binding, only: c_char, c_int, c_null_char
  use gap_bindc_callee_m, only: c_worker
  implicit none

  character(kind=c_char) :: in_buf(16)
  character(kind=c_char) :: out_buf(16)
  character(len=16) :: res
  integer :: n, k
  integer(c_int) :: flag_v, count_v, status1, status2

  n = 3
  flag_v = 2_c_int
  count_v = 5_c_int
  in_buf = c_null_char
  in_buf(1:6) = ['h', 'e', 'l', 'l', 'o', c_null_char]
  out_buf = c_null_char

  ! Triggers `cannot convert 'f2c::fstring<1>*' to 'char*'` on in_buf/out_buf.
  call c_worker(flag_v, count_v, in_buf, out_buf, status1)
  ! Triggers `lvalue required as unary '&' operand` on non-definable scalar args.
  call c_worker(1_c_int, int(n, c_int), in_buf, out_buf, status2)

  res = ' '
  do k = 1, 16
    if (out_buf(k) == c_null_char) exit
    res(k:k) = out_buf(k)
  end do

  if (status1 == 205_c_int .and. status2 == 103_c_int .and. trim(res) == 'hello') then
    print *, 'PASS'
  else
    print *, 'FAIL', status1, status2, trim(res)
  end if
end program gap_bindc_cchar_array_and_rvalue_arg
