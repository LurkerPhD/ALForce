! gap_parameter_case_selector_not_constexpr_variant — 判别变体 (强化测试, 不修改任何既有案例)
!
! 与主案例 `gap_parameter_case_selector_not_constexpr.f90` 是**同一条**缺陷
! (程序单元作用域的 PARAMETER 作 case 选择符时被发成可变 `static`, 于是 case
!  标签不是常量表达式), 但换掉了"常量声明在哪个单元、叫什么名字、初始化式什么
! 形态", 用来否证按实例打特判的代理修法:
!
!   (a) 选择符所在的过程是**模块过程内部的 CONTAINS 子过程**(深度 2), 而常量
!       声明在**外层过程**体内 —— 只能经宿主关联看见。只折"当前单元自己的
!       PARAMETER 表"的修法在这里仍发出 `case win_lo:`:
!         error: the value of 'win_lo' is not usable in a constant expression
!       这正是语料 json_value_module.F90 的形状(选择符在过程体内), 但换成
!       宿主单元, 所以"只修顶层单元"的修法被这条否证。
!
!   (b) 常量名与初始化式全换: `WIN_LO = WIN_BASE * 3 + 1` 是**由另一个常量
!       算出的表达式初始化式**, 且 case 里还用了**常量上下界的区间**
!       `case (WIN_HI + 1 : WIN_HI + 2)` —— 只认"字面量初始化式"、或只折
!       下界不折上界的修法, 在这里失效。
!
!   (c) 同一个常量还有**普通值读取与传参**两种用法(`call take(WIN_LO + WIN_BASE)`
!       经 void*-ABI 传值)。把 PARAMETER 一律退回 `constexpr` 的一刀切修法
!       要为此付出代价 —— 那正是主案例记录的 3.25% 性能回归的来源(取址的
!       `&k` 是 `const void*`, 且 const 限定让 GCC 丢掉热循环优化), 所以本变体
!       让"值读取/传参"与"case 标签"两种用法同时在场。
!
! 数值断言(不只是能编过): 每个分支的返回值都比对**内容**, 折错常量值
! (或区间上下界错位)会打印 FAIL hits= 而不是 PASS。
!
! 判别轴 = case 标签里的名字是**宿主单元**的 PARAMETER, 且它的值由
!   另一个 PARAMETER 算出。
!
! 溯源: 语料 json_value_module.F90 的 7 个 `state_*` (过程体内 PARAMETER,
!   `case (STATE_INITIAL)`) 是同族缺陷; 本变体把声明上移到宿主过程、并把
!   初始化式换成常量表达式。
!
! Fortran:  PASS (gfortran/ifort i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— case 标签不是常量表达式, 无其它杂音)

module gap_case_selector_var_mod
  implicit none
  private
  public :: run_all

contains

  subroutine run_all(hits)
    implicit none
    integer, intent(out) :: hits
    integer :: k, got

    hits = 0
    do k = 0, 9
      call classify(k, got)
      select case (k)
      case (2, 7)
        if (got == 1) hits = hits + 1
      case (8)
        if (got == 2) hits = hits + 1
      case (9)
        if (got == 3) hits = hits + 1
      case default
        if (got == 0) hits = hits + 1
      end select
    end do

    ! probe 是**另一个单元**, 常量声明在它自己体内, 初始化式同为
    ! 常量表达式 —— 普通值读取这一侧必须继续工作。
    if (probe(7) == 1 .and. probe(8) == 2 .and. probe(9) == 3) hits = hits + 1
  end subroutine run_all

  subroutine classify(v, code)
    !! 常量声明在**外层过程体内**; case 标签写在 CONTAINS 子过程里
    implicit none
    integer, intent(in) :: v
    integer, intent(out) :: code

    integer, parameter :: WIN_BASE = 2
    integer, parameter :: WIN_LO = WIN_BASE * 3 + 1     ! 7 —— 由另一个常量算出
    integer, parameter :: WIN_HI = WIN_LO + 1           ! 8

    code = 0
    call pick(v, code)
    call take(WIN_LO + WIN_BASE)      ! 值/传参用法: 必须继续工作
  contains
    subroutine pick(v2, code2)
      implicit none
      integer, intent(in) :: v2
      integer, intent(out) :: code2

      select case (v2)
      case (WIN_BASE, WIN_LO)
        code2 = 1
      case (WIN_HI)
        code2 = 2
      case (WIN_HI + 1 : WIN_HI + 2)
        code2 = 3
      case default
        code2 = 0
      end select
    end subroutine pick
  end subroutine classify

  subroutine take(p)
    implicit none
    integer, intent(in) :: p
    if (p /= 9) then
      print '(A,I0)', 'gap_parameter_case_selector_not_constexpr_variant: FAIL take=', p
      call exit(1)
    end if
  end subroutine take

  integer function probe(v)
    !! 自己的单元作用域常量(表达式初始化式)作 case 选择符
    implicit none
    integer, intent(in) :: v

    integer, parameter :: WIN_BASE = 2
    integer, parameter :: WIN_LO = WIN_BASE * 3 + 1
    integer, parameter :: WIN_HI = WIN_LO + 1
    integer :: c

    select case (v)
    case (WIN_LO)
      c = 1
    case (WIN_HI)
      c = 2
    case (WIN_HI + 1)
      c = 3
    case default
      c = 0
    end select
    probe = c
  end function probe

end module gap_case_selector_var_mod


program gap_parameter_case_selector_not_constexpr_variant
  use gap_case_selector_var_mod, only: run_all
  implicit none

  integer :: hits

  call run_all(hits)

  if (hits == 11) then
    print '(A)', 'gap_parameter_case_selector_not_constexpr_variant: PASS'
  else
    print '(A,I0)', 'gap_parameter_case_selector_not_constexpr_variant: FAIL hits=', hits
    call exit(1)
  end if

end program gap_parameter_case_selector_not_constexpr_variant
