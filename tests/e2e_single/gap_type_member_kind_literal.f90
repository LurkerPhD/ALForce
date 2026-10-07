! gap_type_member_kind_literal — 派生类型成员的初值带 Fortran 的 KIND 后缀时，
! alforce 把源码文本原样写进 C++ 头文件：
!   f2c_r4 time = 0.0_sp;
! g++ 报 error: unable to find numeric literal operator 'operator""_sp'。
! 成员初值的渲染是字面量渲染的一份私有副本，没有走唯一权威
! （param_expr.literal_to_cpp 负责剥掉 `_sp` / `_8` 这类 KIND 后缀）。
!
! 来源: benchmark/020-test-drive/test-drive/src/testdrive.F90
!   integer, parameter :: sp = selected_real_kind(6)
!   type :: junit_output
!     ...
!     real(sp) :: time = 0.0_sp
!   end type junit_output
!
! Fortran:   PASS (prints 1.50000000 then PASS)
! alforce:   FAIL (build: unable to find numeric literal operator 'operator""_sp')
module gap_member_kind_literal_m
  implicit none

  integer, parameter :: sp = selected_real_kind(6)
  integer, parameter :: dp = selected_real_kind(15)

  type :: probe_t
    real(sp) :: half = 0.5_sp
    real(dp) :: whole = 2.0_dp
    integer  :: k = 3
  end type probe_t

end module gap_member_kind_literal_m


program gap_member_kind_literal
  use gap_member_kind_literal_m
  implicit none
  type(probe_t) :: p
  p%half = p%half + 1.0_sp
  print *, p%half
  if (p%whole == 2.0_dp .and. p%k == 3) then
    print *, 'PASS'
  else
    print *, 'FAIL'
  end if
end program gap_member_kind_literal
