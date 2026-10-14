! gap_contains_host_array_result_var — a CONTAINS child that references its
! HOST FUNCTION's **ARRAY-valued** result variable, and a host FUNCTION that
! names its result with a RESULT clause.
!
! 判别变体: 针对 gap_host_result_var_in_contains_lambda 的两个"显然的代理修法"
! 各设一轴, 使它们在本文件上失败。
!
! ── 轴 1: 结果变量的名字不能从"宿主单元名"推出来 (RESULT 子句) ──────────
!
! 宿主 `function probe_of(n) result(acc)` 的宿主关联结果变量叫 `acc`,
! 而宿主单元名是 `probe_of`。任何"把 `name == parent_unit_name` 当成
! 宿主结果变量判据"的修法在这里都认不出 `acc` —— 它发裸名 `acc`(未声明)。
! 正确判据必须读**结果变量自己的名字**(宿主单元的 RESULT 子句 / 无子句时
! 的函数名), 而不是把它等同于单元名。
!
! ── 轴 2: 宿主结果的 C++ 名字依赖结果的**形状** (标量 vs 数组) ────────
!
! 标量结果的 C++ 标识符是函数序言的 `_ret_<unit>_` 槽; **数组结果没有这个槽**
! —— 它的结果变量是隐藏结果缓冲区上的 body-local `f2c::arr` 视图, 标识符**就是
! Fortran 结果名本身**(见 src/lowering: `_array_result_view_init`,
! `is_array_result_var`)。所以"凡宿主结果变量一律改名成 `_ret_<host>_`"的修法
! 在 `function build3(n) result(vec)` 上会发出 `_ret_build3_` —— 一个谁也没声明的
! 标识符, 而这个文件里正确的一侧(lambda 里的 `vec(i) = k`)必须保持 `vec`。
!
! 两个轴的判定在生成的 C++ 里逐字可见: 宿主 lambda 体内的引用必须分别是
! `_ret_probe_of_`(标量) 与 `vec`(数组视图)。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — 'acc' / '_ret_build3_' was not declared)

! 轴 1 + 轴 2 的宿主单元
module gap_charv_m
  implicit none
contains

  ! 轴 1: 宿主 FUNCTION 带 RESULT 子句, 名字与函数名不同, 被 CONTAINS 子过程写。
  function probe_of(n) result(acc)
    implicit none
    integer,intent(in) :: n
    integer            :: acc

    acc = n
    call bump(4)

  contains

    ! 坏路径: 写宿主结果变量 `acc`(C++ 里是 `_ret_probe_of_`, 不是 `acc`,
    ! 也不是 `probe_of`)
    subroutine bump(k)
      implicit none
      integer,intent(in) :: k

      acc = acc + k
      if (k > 0) acc = acc * 2
    end subroutine bump

  end function probe_of

  ! 轴 2: 宿主 FUNCTION 的结果变量是**数组**; CONTAINS 子过程按下标写它。
  function build3(n) result(vec)
    implicit none
    integer,intent(in) :: n
    integer            :: vec(3)

    vec = 0
    call fill(n)

  contains

    subroutine fill(k)
      implicit none
      integer,intent(in) :: k

      ! 整数组引用: 这条走的是 _lower_variable(→ 宿主结果变量规则), 不是
      ! 下标路径 —— 代理修法"凡宿主结果一律改名为 _ret_<host>_"正是死在这里
      ! (发 _ret_build3_, 未声明)。
      vec = k
      vec(2) = k + 1
      vec(3) = k + 2
    end subroutine fill

  end function build3

end module gap_charv_m

! 对照: 宿主 SUBROUTINE 没有任何结果变量 —— 名字等于**宿主模块名**的哑元
! 必须保持它自己的声明拼写(不能被任何"宿主结果变量"规则认领)。
module reg_mod
  implicit none
contains

  subroutine reg_sub(reg_mod, out)
    implicit none
    integer,intent(in)  :: reg_mod
    integer,intent(out) :: out

    out = reg_mod
    call scale(3)
    out = out + reg_mod

  contains

    subroutine scale(f)
      implicit none
      integer,intent(in) :: f

      out = out * f
    end subroutine scale

  end subroutine reg_sub

end module reg_mod

program gap_contains_host_array_result_var
  use gap_charv_m
  use reg_mod
  implicit none
  integer :: v(3)
  integer :: o

  ! probe_of(1): acc = 1; bump(4): acc = (1+4)*2 = 10
  if (probe_of(1) /= 10) then
     print *, 'FAIL probe_of', probe_of(1)
     stop
  end if

  ! build3(4) => vec = (/4, 5, 6/)
  v = build3(4)
  if (any(v /= (/ 4, 5, 6 /))) then
     print *, 'FAIL build3', v
     stop
  end if

  ! reg_sub(7): out = 7; scale(3): out = 21; out = 21 + 7 = 28
  call reg_sub(7, o)
  if (o /= 28) then
     print *, 'FAIL reg_sub', o
     stop
  end if

  print *, 'PASS'
end program gap_contains_host_array_result_var
