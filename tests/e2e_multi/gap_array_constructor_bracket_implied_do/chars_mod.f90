! gap_array_constructor_bracket_implied_do — 来源: benchmark/016-json-fortran
!   json-fortran/src/json_string_utilities.F90:794
!
! 生产周期: json_string_utilities.F90  失败: F2C_FAIL (cascade -> H008)
!
! 根因: 数组构造器的 ac-value 允许是一个 implied-DO (F2018 R769/R770/R771),
!       而 `[...]` 与 `(/ ... /)` 是同一个产生式的两种拼写 —— 分隔符不是语法
!       差别。解析器却只让 `(/ ... /)` 走 _try_parse_implied_do，`[...]`
!       走的 _parse_expression_list 完全不认 implied-DO:
!
!         character(len=1),parameter :: valid_chars = &
!             [ (achar(i),i=48,57), & ! decimal digits
!               (achar(i),i=65,70), & ! capital A-F
!               (achar(i),i=97,102) ] ! lowercase a-f
!
!       → 解析报错 "Expected ')' ... ','" → 整个 module 解析失败 →
!       step_fallback 把文件拆成散装 procedure, module 结构丢失 →
!       本 module 的 `interface to_c` 不再登记进 ctx.interface_map →
!       调用方 (main.f90) 的 to_c(...) 退化成隐式 REAL (首字母 t) →
!       generic type-bound `get` 的类型派发找不到匹配的具体过程 →
!       `me%get` 的 HirMemberAccess 留在 cpp_type=None → H008 致命错误。
!
! Fortran:   通过 (编译并运行，输出 VAL=65)
! alforce:   失败 (H008: unit 'SET_CHAR' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)
!
! 本用例是一个"广义 implied-DO 拼写"的最小复现: module A 声明 general
! 接口 (并含一个 `[...]` implied-DO 数组构造器)，module B 用一个 generic
! type-bound 绑定把 A 的接口结果当实参传进去。A 的 module 结构一旦丢失,
! B 就报出与 016 相同的 H008。

module chars_mod
  implicit none
  private
  public :: to_c

  ! A generic interface whose name starts with 't': if this module's结构
  ! 丢失, the caller's `to_c(x)` falls back to implicit REAL and the
  ! type-bound dispatch below cannot match.
  interface to_c
     module procedure to_c_int
  end interface

contains

  pure function to_c_int(n) result(s)
    integer, intent(in) :: n
    character(len=1) :: s
    s = achar(n)
  end function to_c_int

  ! The bracketed implied-DO array constructor — the construct that today
  ! fails to parse and costs the whole module.
  subroutine hex_pair(c)
    character(len=1), intent(out) :: c(2)
    integer :: i
    c = [ (achar(i), i=48,49) ]
  end subroutine hex_pair

end module chars_mod
