! gap_case_multi_selector_shared_body_variant — 判别变体 (强化测试, 不修改任何既有案例)
!
! 与主案例 `gap_case_multi_selector_shared_body.f90` 是**同一条**缺陷
! (一个 Fortran CASE 带多个选择符 ⇒ 多个 CppCase 共享同一批语句对象 ⇒
! 体内物化的临时量声明被 `dedup_cpp_var_decls` 一并删掉), 但换掉了产生该
! 声明的机制与名字, 用来否证"按名字豁免 dedup"的代理修法:
!
!   (a) CASE (1, 2) 体内是一个**嵌套的 CHARACTER SELECT** —— C++ 的 switch
!       要求整数控制表达式, 所以它落成 if 链, 并在**外层 case 体的顶层**
!       物化 `auto _f2c_sw_val_<n>`。这个名字既不是 `_f2c_retbuf_*`(主案例
!       落点一) 也不是 `_do_end_*`(主案例落点二), 是**第三个**生产者。
!       "把 `_f2c_retbuf_` / `_do_end_` 前缀从 dedup 里豁免掉"的修法在这里
!       照样留下 `error: '_f2c_sw_val_1' was not declared in this scope`。
!
!   (b) CASE (3, 4) 体内是被调函数 `glue3` 的隐藏结果缓冲区, 宽度是
!       `len(a) + len(b) + 1` —— 与主案例 `j` 的 `len(a)+len(b)` 不同,
!       缓冲区名 `_f2c_retbuf_glue3_0` 也是新的。按被调函数名或按宽度表达式
!       特判的修法在这里失效。
!
! 数值断言(不只是能编过): 每个分支的自检都比对**运行结果**, 而不是只求
!   编译通过 —— 共享句体若被复制成"两份互不相干的体", 行为仍应一致; 若
!   声明被删, 则根本编不过。任一分支结果不对会打印 FAIL, 而不是 PASS。
!
! 判别轴 = **一个 Fortran CASE 带多个选择符, 且其体内在顶层产生临时量声明**。
!   三条对照:
!     - 单选择符 (`case (7)`) 同机制 → 编译通过 (前提: 单选择符不复制句体);
!     - 多选择符 (`case (1, 2)`) → 声明消失, `not declared`;
!     - 多选择符但体内无顶层临时量 (`case (8, 9)`) → 无声明可删, 编译通过。
!
! 独立性: 与主案例是**同一条**根因的两个不同落点族; 判别变体只加机制, 不
!   新增缺陷。
!
! Fortran:  PASS (gfortran/ifort i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— `not declared`, 无其它杂音)

module gap_msc_var_util
  implicit none
  private
  public :: glue3, sink
contains

  pure function glue3(a, b) result(r)
    !! CHARACTER*(*) 结果, 宽度与主案例不同: len(a) + len(b) + 1
    character(len=*), intent(in) :: a, b
    character(len=len(a)+len(b)+1) :: r
    r = a // b // '.'
  end function glue3

  subroutine sink(msg, o)
    !! 把结果作为**实参**转发, 迫使调用点 materialize 隐藏结果缓冲区
    character(len=*), intent(in) :: msg
    character(len=*), intent(out) :: o
    o = msg
  end subroutine sink

end module gap_msc_var_util


module gap_msc_var_mod
  use gap_msc_var_util, only: glue3, sink
  implicit none
  private
  public :: classify2

contains

  subroutine classify2(k, tag, out)
    !! 一个 CASE 带**两个**选择符: 两个 CppCase 共享同一句话体
    integer, intent(in) :: k
    character(len=*), intent(in) :: tag
    character(len=*), intent(out) :: out
    integer :: i, acc

    select case (k)
    case (1, 2)
      ! 体内一个**嵌套的 CHARACTER SELECT** ⇒ 外层 case 体顶层物化
      ! `auto _f2c_sw_val_<n>` (既非 retbuf 也非 do_end)
      select case (tag)
      case ('x')
        out = 'x-hit'
      case default
        out = 'x-other'
      end select
    case (3, 4)
      ! 体内一次 CHARACTER*(*) 函数调用, 结果作为**实参**转发 ⇒ 调用点
      ! materialize 出隐藏结果缓冲区声明 `_f2c_retbuf_glue3_0`
      call sink(glue3('Error in classify2:', ' other'), out)
    case (7)
      ! 对照一: **单**选择符, 同一机制 —— 不复制句体, 不会缺声明
      select case (tag)
      case ('x')
        out = 'solo-hit'
      case default
        out = 'solo-other'
      end select
    case (8, 9)
      ! 对照二: 多选择符但体内无顶层临时量
      out = 'no-temp'
    case default
      acc = 0
      do i = 1, 3
        acc = acc + i
      end do
      if (acc == 6) then
        out = 'default'
      else
        out = 'default-bad'
      end if
    end select
  end subroutine classify2

end module gap_msc_var_mod


program gap_case_multi_selector_shared_body_variant
  use gap_msc_var_mod, only: classify2
  implicit none

  character(len=40) :: s
  integer :: bad

  bad = 0

  call classify2(1, 'x', s)
  print '(A,A,A)', 'k=1: s=[', trim(s), ']'
  if (trim(s) /= 'x-hit') bad = bad + 1

  call classify2(2, 'x', s)
  print '(A,A,A)', 'k=2: s=[', trim(s), ']'
  if (trim(s) /= 'x-hit') bad = bad + 1

  call classify2(2, 'y', s)
  print '(A,A,A)', 'k=2y: s=[', trim(s), ']'
  if (trim(s) /= 'x-other') bad = bad + 1

  call classify2(3, 'x', s)
  print '(A,A,A)', 'k=3: s=[', trim(s), ']'
  if (trim(s) /= 'Error in classify2: other.') bad = bad + 1

  call classify2(4, 'x', s)
  print '(A,A,A)', 'k=4: s=[', trim(s), ']'
  if (trim(s) /= 'Error in classify2: other.') bad = bad + 1

  call classify2(7, 'x', s)
  print '(A,A,A)', 'k=7: s=[', trim(s), ']'
  if (trim(s) /= 'solo-hit') bad = bad + 1

  call classify2(9, 'x', s)
  print '(A,A,A)', 'k=9: s=[', trim(s), ']'
  if (trim(s) /= 'no-temp') bad = bad + 1

  call classify2(5, 'x', s)
  print '(A,A,A)', 'k=5: s=[', trim(s), ']'
  if (trim(s) /= 'default') bad = bad + 1

  print '(A,I0)', 'bad=', bad
  if (bad == 0) print '(A)', 'PASS'

end program gap_case_multi_selector_shared_body_variant
