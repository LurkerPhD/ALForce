! gap_local_parameter_expr_initializer_decl_dropped_variant.f90
!
! 判别变体 —— 专门让"显然的代理修法"失败 (AGENTS.md §5)。
!
! 本体案例(gap_local_parameter_expr_initializer_decl_dropped)钉的是"局部
! PARAMETER 的初始化式含内建调用时整条声明消失"。它只要求: 编译通过 + 打印
! PASS。而让这**一个**算例通过的最省事修法有两个, 都不是根因修复:
!
!   P1. 把声明补上但不给初值(或给 `{}`/`{0}`) —— 引用于是有了名字, BUILD 过,
!       但常量的**值**变成 0。
!   P2. 把该常量提到**文件作用域**去发一个 static —— 看起来"更统一",
!       但局部 PARAMETER 是**程序单元作用域**的 (F2018 19.3.1), 同一个文件里
!       两个单元各有一个同名常量时, 二者会合并/冲突。
!
! 本变体把这两个代理修法各自钉死:
!
!   * 每个常量都打印自己的值, 并**用 gfortran 的参考值自检** —— P1 打印 0,
!     DIFF 立刻暴露。
!   * 同一个 module 的**两个**子程序各声明一个**同名** TOL, 初值不同
!     (100*epsilon vs 200*epsilon), 两条路径各自取值并校验 —— P2 会让其中一个
!     拿到另一个的值(或直接重复定义), DIFF/编译失败暴露。
!
! 同时保留本体案例的判别轴: 初始化式是"内建调用参与的算式"
! (100*epsilon(...)), 不是纯字面量算式(那个本来就能折), 也不是裸的内建调用。
!
! 参考值(与 src/param_expr.py 的 REAL 模型一致, gfortran 实测):
!   epsilon(1.0d0) = 2.2204460492503131e-16
!   100*epsilon    = 2.2204460492503131e-14
!   200*epsilon    = 4.4408920985006262e-14
!
! 自检: error_cnt 必须为 0, 且打印 'PASS'、退出码 0。

module gap_lpexpr_variant_mod
  implicit none
  private
  public :: check_low, check_high

contains

  subroutine check_low(x, error_cnt)
    !! 本单元的 TOL: 100*epsilon
    implicit none
    real(8), intent(in)  :: x
    integer, intent(out) :: error_cnt

    real(8), parameter :: TOL = 100*epsilon(1.0d0)
    real(8) :: term

    error_cnt = 0
    term = 100.0d0*epsilon(1.0d0)

    print '(A,ES24.16)', 'low  TOL=', TOL
    if (TOL /= term) then
      print '(A)', 'low  FAIL: value'
      error_cnt = error_cnt + 1
    end if
    if (abs(x - 1.0d0) <= TOL) then
      print '(A)', 'low  PASS'
    else
      print '(A)', 'low  FAIL'
      error_cnt = error_cnt + 1
    end if

  end subroutine check_low

  subroutine check_high(x, error_cnt)
    !! 同名常量, 不同初值 —— 文件作用域合并/重复定义会在这里露馅
    implicit none
    real(8), intent(in)  :: x
    integer, intent(out) :: error_cnt

    real(8), parameter :: TOL = 200*epsilon(1.0d0)
    real(8) :: term

    error_cnt = 0
    term = 200.0d0*epsilon(1.0d0)

    print '(A,ES24.16)', 'high TOL=', TOL
    if (TOL /= term) then
      print '(A)', 'high FAIL: value'
      error_cnt = error_cnt + 1
    end if
    if (abs(x - 1.0d0) <= TOL) then
      print '(A)', 'high PASS'
    else
      print '(A)', 'high FAIL'
      error_cnt = error_cnt + 1
    end if

  end subroutine check_high

end module gap_lpexpr_variant_mod


program gap_local_parameter_expr_initializer_decl_dropped_variant
  use gap_lpexpr_variant_mod, only: check_low, check_high
  implicit none

  integer :: error_cnt

  call check_low(1.0d0, error_cnt)
  call check_high(1.0d0, error_cnt)
  print '(A,I0)', 'error_cnt=', error_cnt
  if (error_cnt == 0) print '(A)', 'PASS'

end program gap_local_parameter_expr_initializer_decl_dropped_variant
