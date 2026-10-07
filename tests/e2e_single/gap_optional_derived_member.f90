! gap_optional_derived_member — OPTIONAL 派生类型哑元的「分量访问」生成
! `*static_cast<T*>(_p_x).member`：指针解引用没有括号，C++ 按优先级把它
! 解析成 `*(static_cast<T*>(_p_x).member)`，g++ 报
!   error: request for member 'uid' in '(junit_output*)_p_junit', which is of
!          pointer type (maybe you meant to use '->' ?)
! OPTIONAL 哑元的解引用是在**使用点**内联展开的（为了保留 void* 给
! PRESENT() 判断），所以任何后置运算符（.member、[i]、(args)）都会与它
! 错误结合 —— 根因是 CppPtrDeref 渲染的表达式没有作为 primary 括号化。
!
! 来源: benchmark/020-test-drive/test-drive/src/testdrive.F90
!   type(junit_output), intent(inout), optional :: junit
!   if (present(junit)) then
!     junit%uid = junit%uid + 1
!     junit%timestamp = ...
!   end if
! （junit_push_suite / junit_push_test，60+ 处编译错误同一个根因。）
!
! Fortran:   PASS (prints 4 then 0)
! alforce:   FAIL (build: request for member in pointer type)
module gap_optional_derived_member_m
  implicit none

  type :: counter_t
    integer :: n = 0
  end type counter_t

contains

  !> 可选哑元存在时把 n 加 1 并报告
  subroutine bump(c)
    type(counter_t), intent(inout), optional :: c
    if (present(c)) then
      c%n = c%n + 1
    end if
  end subroutine bump

  !> 可选哑元缺席时什么都不做（同样的使用点解引用，走 PRESENT() 假分支）
  subroutine bump_absent(c)
    type(counter_t), intent(inout), optional :: c
    if (present(c)) then
      c%n = c%n + 1
    end if
  end subroutine bump_absent

end module gap_optional_derived_member_m


program gap_optional_derived_member
  use gap_optional_derived_member_m
  implicit none
  type(counter_t) :: c
  integer :: i

  do i = 1, 4
    call bump(c)
  end do
  call bump_absent()
  print *, c%n
end program gap_optional_derived_member
