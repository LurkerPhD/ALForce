! gap_proc_ptr_component_default_init — a derived type's procedure-pointer
! component declared WITH a default initializer (`=> proc`) must still hold
! that default when an object is created and the component is called WITHOUT
! ever being assigned.
!
! 判别轴 = 分量的初值来自「类型声明」本身
!   (`procedure(iface), pointer, nopass :: apply => triple`),
! 而不是对象构造之后的一次赋值。
! 生成端把该分量落成一个裸 `void* apply;`, 声明里的 `=> triple` 被丢弃:
!   调用经空函数指针间接跳转 ⇒ SIGSEGV(或调用到地址 0)。
! 对照组 = 同一分量在调用前被显式赋值(今天已工作), 用来把
! 「经过程指针分量调用」这个共同机制从判据里排除 —— 只有「默认初值」
! 那一臂才能让本用例变红。
!
! 来源: benchmark/016-json-fortran json_value_module.F90:308
!   procedure(parser_func),pointer :: parse_value => parse_value_recursive
!   json_initialize 只在 `if (present(parser_mode))` 内赋值, 而
!   json_parse_file 不带 parser_mode 调用它 ⇒ 该分量必须保持声明里的默认值,
!   生成的 C++ 里却是 0 ⇒ 016-json-fortran 全 C++ 构建里 55/56 用例 SIGSEGV。
!
! Fortran:   PASS (gfortran 编译+运行, 打印 PASS)
! alforce:   FAIL (SIGSEGV —— 分量是空指针)

module gppcdi_m
  implicit none

  abstract interface
     subroutine scale_iface(x, y)
       integer, intent(in)  :: x
       integer, intent(out) :: y
     end subroutine scale_iface
  end interface

  type :: scaler_t
     procedure(scale_iface), pointer, nopass :: apply => triple
     integer :: tag = 0
  end type scaler_t

contains

  subroutine triple(x, y)
    integer, intent(in)  :: x
    integer, intent(out) :: y
    y = 3 * x
  end subroutine triple

end module gppcdi_m


program gap_proc_ptr_component_default_init
  use gppcdi_m
  implicit none
  type(scaler_t) :: s
  integer :: r
  logical :: ok

  ! RED arm: the component is NEVER assigned — the default written on the
  ! type declaration (`=> triple`) must still be in effect.
  call s%apply(7, r)
  ok = (r == 21)

  ! CONTROL: the same call with the component assigned first (already works).
  s%apply => triple
  call s%apply(4, r)
  ok = ok .and. (r == 12)

  if (ok) then
    print *, 'PASS'
  else
    print *, 'FAIL'
  end if
end program gap_proc_ptr_component_default_init
