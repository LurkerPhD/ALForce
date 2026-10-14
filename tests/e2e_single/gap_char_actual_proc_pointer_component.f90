! gap_char_actual_proc_pointer_component — a call through a derived type's
! procedure-pointer COMPONENT must pass the hidden CHARACTER length in the
! slot its interface declares, not flatten the whole signature to void*.
!
! 判别轴 = 被调过程经 `o%conv_impl` 组件调用, 且该接口有 **CHARACTER*(*) 哑元**。
! 生成端把函数指针签名写成全 `void*`(`CppFunctionPtrCall`), 于是隐藏字符长度
! `s.size()`(size_t) 直接撞上 `void*` 形参 ⇒ 编不过。且该签名与真实被调过程
! (`F2C_ABI_MODULE(mpp,conv_impl)(void*, void*, f2c_i4)`) 的**长度槽位宽不符**,
! 即使侥幸编过, 值也应落在被调方声明的那个整数槽里。
!
! 断言只看 ABI 是否把参数正确送达(数值), 不使用格式化输出 ——
! `print '(A,F0.1)'` 的前导空白是与本族无关的另一问题, 会掩盖本族的判据。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — invalid conversion from 'size_t' to 'void*')

module mpp
  implicit none

  abstract interface
     subroutine conv_iface(s, r)
       character(len=*), intent(in) :: s
       real, intent(out)            :: r
     end subroutine conv_iface
  end interface

  type :: conv_t
     procedure(conv_iface), nopass, pointer :: conv_impl
  end type conv_t

contains

  subroutine conv_impl(s, r)
    character(len=*), intent(in) :: s
    real, intent(out)            :: r
    read(s,*) r
  end subroutine conv_impl

  ! (a) Direct call: the hidden CHARACTER length is passed into the slot the
  !     declaration reserved for it (f2c_i4) -> fine either way.
  subroutine via_direct(s, r)
    character(len=*), intent(in) :: s
    real, intent(out)            :: r
    call conv_impl(s, r)
  end subroutine via_direct

  ! (b) Call through the procedure-pointer COMPONENT, whose signature is
  !     spelled inline as all-void* and therefore must void*-cast the length.
  subroutine via_component(o, s, r)
    type(conv_t), intent(in)     :: o
    character(len=*), intent(in) :: s
    real, intent(out)            :: r
    call o%conv_impl(s, r)
  end subroutine via_component

end module mpp

program gap_char_actual_proc_pointer_component
  use mpp
  implicit none
  type(conv_t) :: o
  real :: r
  logical :: ok

  o%conv_impl => conv_impl

  call via_direct('2.5', r)
  ok = abs(r - 2.5) < 1.0e-6

  call via_component(o, '3.5', r)
  ok = ok .and. abs(r - 3.5) < 1.0e-6

  if (ok) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_char_actual_proc_pointer_component
