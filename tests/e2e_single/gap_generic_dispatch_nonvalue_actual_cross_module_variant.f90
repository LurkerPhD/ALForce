! gap_generic_dispatch_nonvalue_actual_cross_module_variant.f90
!   — 判别变体: 被转发的过程【不在调用方/泛型所属的模块里】, 而是另一个
!     模块 (gap_gnda_xm_cb_mod) 的模块过程, 通过 USE 关联取到名字。
!
! 与主案例 gap_generic_dispatch_nonvalue_actual.f90 同一根因 —— 泛型
! type-bound 引用的判别实参是一个【过程名】, 而「过程」在派发里没有一种可
! 比较的身份 (实参侧被隐式定型成 f2c_i4 / 形参侧 'void' / 设计符侧
! CppPointerType(void*) 的 identity 曾是 None)。本变体只改【过程与调用方
! 的从属关系】: 主案例的过程与泛型同属一个模块, 本变体的过程定义在另一个
! 模块, 调用方经 USE 关联取到它。
!
! 为什么必须留这个案例: 最自然的代理修法有两类, 主案例与已有变体都拦不住
! 它们 ——
!   * 按【形状】认过程: 只认 "本模块 CONTAINS 里定义的过程" (主案例的形状),
!     跨模块的过程名在本模块既不是 dummy 也没有声明, 这种修法会把它重新交
!     给隐式定型;
!   * 按【定义处】拼符号: 生成调用时把过程当成裸 ABI 名 (&my_cb_) 或按调用
!     方自己的模块拼 (F2C_ABI_MODULE(gap_gnda_xm_mod, my_cb)), 二者都没有
!     定义; 定义只写在它自己的模块上 (F2C_ABI_MODULE(gap_gnda_xm_cb_mod,
!     my_cb))。
! 也就是说, 这个案例同时钉住 (1) "过程身份由符号表按名回答, 与它定义在哪
! 无关" 和 (2) "取地址要写在定义它的模块的修饰符号上"。
!
! 与另一个变体 (_variant.f90, 生产里的 KEYWORD 写法) 的区别: 那个管关联
! 路径 (位置 vs keyword), 这个管过程自身的归属。
!
! Fortran:   通过 (4 个配置均 exit 0, stdout 有 PASS 自检, stderr 为空)
! alforce:   失败 (error[H008]: unit 'RUN' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

! 过程的归属地: 与泛型、与调用方都不是同一个模块。
module gap_gnda_xm_cb_mod
  implicit none
  integer :: hits = 0
contains
  subroutine my_cb(i, count)
    implicit none
    integer, intent(in) :: i, count
    hits = hits + i + count
  end subroutine my_cb
end module gap_gnda_xm_cb_mod


module gap_gnda_xm_mod
  implicit none
  private
  public :: run

  abstract interface
    subroutine cb_iface(i, count)
      implicit none
      integer, intent(in) :: i, count
    end subroutine cb_iface
  end interface

  type, public :: holder
    integer :: n = 0
  contains
    procedure, pass(me) :: put_scalar
    procedure, pass(me) :: put_cb
    generic, public :: put => put_scalar, put_cb
  end type holder

contains

  subroutine put_scalar(me, v, found)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v
    logical, intent(out), optional :: found
    if (present(found)) found = .true.
    me%n = v
  end subroutine put_scalar

  subroutine put_cb(me, path, cb, found)
    class(holder), intent(inout) :: me
    character(len=*), intent(in) :: path
    procedure(cb_iface) :: cb
    logical, intent(out), optional :: found
    if (present(found)) found = .true.
    me%n = len(path)
    call cb(1, 2)
  end subroutine put_cb

  subroutine run()
    ! The procedure actual comes from ANOTHER module (use association).
    use gap_gnda_xm_cb_mod, only: my_cb
    type(holder) :: h
    call h%put(path='abc', cb=my_cb)
    print '(A,I0)', 'N=', h%n
  end subroutine run

end module gap_gnda_xm_mod


program gap_generic_dispatch_nonvalue_actual_cross_module_variant
  use gap_gnda_xm_mod
  use gap_gnda_xm_cb_mod, only: hits
  implicit none
  call run()
  print '(A,I0)', 'HITS=', hits
  if (hits == 3) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_generic_dispatch_nonvalue_actual_cross_module_variant
