! gap_defined_operator_inactive_interface.F90
!   来源: benchmark/016-json-fortran/json-fortran/src/json_string_utilities.F90
!         —— 模块级 `interface operator(//)` 位于 `#ifdef USE_UCS4` 之内, 而
!            016 的构建只带 `-DINT32 -DREAL64`, **没有** USE_UCS4。
!         生产周期: 016-json-fortran 全量 all-C++ 构建 —— 56 个用例全部
!         SIGSEGV, gdb 显示 ucs4_join_default 无限自递归。
!
! 根因: 类型声明收集 (TypeDeclPass._collect_hir_interfaces) 把 **非活动**
!       条件分支里声明的 `INTERFACE` 块照收进 ctx.interface_map, 没有去问
!       "本文件的构建是否编译这一行" (src/hir/branch_scope.is_compiled ——
!       编译器里 module_use_pass / symbol_collector / kind_resolution /
!       generic_interface_resolve 都按它过滤, 唯独这个收集点漏了)。于是
!       程序里本该由别的机制决定的运算符引用, 被解析到那个 module procedure。
!
! 判别轴: `INTERFACE` 块所在的 `#ifdef` 分支必须 **非活动**。
!       - 非活动分支 (本文件的 `#ifdef USE_UCS4`): 它声明的 `operator(//)`
!         对正在构建的程序不存在, 活动代码里 `a // b` (a, b 为派生类型 t)
!         必须由 **m_active 模块级** 的接口承担 -> cat_active -> 12。
!         现在 (未修复) 泄漏进来的 m_inactive 接口在 ctx.interface_map 里
!         按名覆盖了 m_active 的 `operator(//)`, `a // b` 被解析到 cat_leak
!         -> -1, 结果与 Fortran 不符 -> 红。
!       - 活动分支 (对照臂 CONTROL, `interface operator(+)`): 一个 **没有**
!         任何条件编译保护的模块级定义运算符, 必须照常解析到 add_active
!         -> 1003。对照臂使本案例不是 "只要不绑定就算过": 该绑的必须照绑。
!
! Fortran:   通过 (编译并运行, 输出 "...: ok")
! alforce:   失败 (生成的 C++ 里 `a // b` 变成对 cat_leak 的调用, 打印 FAILED)
!
! 说明: 本案例只用 **标准内建可移植** 的设施 —— 一个派生类型 + 模块级
!       `operator(//)` / `operator(+)`。不使用自定义点式运算符 (`.join.`,
!       harness 给参考编译器的 `-fdec` 会把它读成 DEC 结构分量), 也不需要
!       第二个字符 kind (ISO_10646 是 gfortran 扩展, ifort 的
!       selected_char_kind 返回 -1): gfortran 与 ifort 在各自的 harness 标志下
!       都能编过并跑出同一行。
!
! 期望修复方向 (仅作参考, 由 alforce-tdd 定夺): 收集 `INTERFACE` 块时
!       像其它读取点一样先问 branch_scope.is_compiled(stmt) —— 非活动
!       分支声明的接口对正在构建的程序不存在。

! 活动模块 (CONTROL): 这里的两个 `interface operator` 都没有条件编译保护,
! 构建一定编译它们, 所以 `a // b` 必须到 cat_active、`a + b` 必须到 add_active。
module m_active
  implicit none

  type :: t
     integer :: code = 0
  end type t

  interface operator(//)
     module procedure cat_active
  end interface

  interface operator(+)
     module procedure add_active
  end interface

contains

  ! 派生类型的连接: 固有 `//` 不支持派生类型, 只能由本 specific 承担。
  function cat_active(a, b) result(r)
    type(t), intent(in) :: a, b
    type(t) :: r
    r%code = a%code * 10 + b%code
  end function cat_active

  ! 对照臂的 specific。
  function add_active(a, b) result(r)
    type(t), intent(in) :: a, b
    type(t) :: r
    r%code = a%code + b%code + 1000
  end function add_active

  ! 被测臂的调用点: `a // b` 必须到 cat_active -> 12。
  integer function use_concat() result(r)
    type(t) :: a, b, c
    a%code = 1
    b%code = 2
    c = a // b
    r = c%code
  end function use_concat

  ! 对照臂的调用点: `a + b` 必须到 add_active -> 1003。
  integer function use_plus() result(r)
    type(t) :: a, b, c
    a%code = 1
    b%code = 2
    c = a + b
    r = c%code
  end function use_plus

end module m_active


! 被测臂: `interface operator(//)` 位于构建 **不编译** 的分支内。
module m_inactive
  use m_active, only: t
  implicit none

#ifdef USE_UCS4
  ! 016 的构建不带 -DUSE_UCS4, 这一块不被编译 -> 对程序不存在。
  interface operator(//)
     module procedure cat_leak
  end interface
#endif

contains

  ! 一旦上面的接口被误收, `a // b` 会被解析到这里 -> -1。
  function cat_leak(a, b) result(r)
    type(t), intent(in) :: a, b
    type(t) :: r
    r%code = -1
  end function cat_leak

end module m_inactive


program gap_defined_operator_inactive_interface
  use m_active, only: use_concat, use_plus
  implicit none
  logical :: ok

  ok = .true.
  if (use_concat() /= 12)   ok = .false.   ! 非活动接口必须缺席
  if (use_plus()   /= 1003) ok = .false.   ! 模块级定义运算符 (对照臂)

  if (ok) then
     write(*, '(A)') 'gap_defined_operator_inactive_interface: ok'
  else
     write(*, '(A)') 'gap_defined_operator_inactive_interface: FAILED'
     stop 1
  end if
end program gap_defined_operator_inactive_interface
