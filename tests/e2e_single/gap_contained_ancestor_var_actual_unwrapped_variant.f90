! gap_contained_ancestor_var_actual_unwrapped_variant.f90
!   形状变体 of gap_contained_ancestor_var_actual_unwrapped.
!
! 与主案例同源（宿主变量经 type-bound 引用作为实参写出时被当成过程名），
!   但把判据从主案例的两种形状上挪开，专门让「代理修法」失败：
!
!   (A) 引用的子程序是【孙子层】：实参写在 PROGRAM → go → inner 的最内层，
!       到宿主变量要跨【两跳】宿主关联。只按「直接父 unit」找一次（或按
!       单元名反查）的修法在这里失败。
!   (B) 宿主变量的名字【同时是一个工程过程名】（`get_value` 既是模块过程，
!       又是 PROGRAM 说明部分的 INTEGER）。判据只查「本单元自己是否声明了
!       这个名字」（lookup_current）的修法，在同一 unit 里对模块变量
!       （gap_generic_sibling_proc_dummy_module_var_variant）能过，在这里
!       必须仍然失败：`get_value` 是【宿主 PROGRAM 的 INTEGER】，
!       unit_names 里有同名过程 ⇒ 老代码发射 `&get_value_`（无定义符号）。
!
!   (C) 兄弟具体过程带 procedure 哑元（get_array 的 CB）——与主案例一致，
!       保证判据不是「哑元表里没有 procedure」这种偶然。
!
! 参考编译器把该实参关联到 get_value 的第 2 个哑元 INTEGER OUT（实参是
!   INTEGER 实体），所以它按【值】传递：生成必须是 `&get_value`（宿主实体），
!   既不是 `&get_value_`（过程拼写），也不是被派发到 get_array。
!
! Fortran:   通过（gfortran i4/i8/r8 编译 + 运行 exit 0，stdout 有 PASS 自检）
! alforce:   修复前失败（CPP_BUILD_FAIL: 'get_value_' was not declared in this
!                   scope; did you mean 'gap_cavau_variant_mod::get_value'?）

module gap_cavau_variant_mod
  implicit none

  abstract interface
     subroutine cb_iface(element, i, count)
       implicit none
       integer, intent(in) :: element, i, count
     end subroutine cb_iface
  end interface

  type :: getter_t
     integer :: stored = 13
   contains
     procedure :: get_value
     procedure :: get_array
     generic :: get => get_value, get_array
  end type getter_t

contains

  ! 具体过程 A：第 2 个哑元是【值】哑元。
  subroutine get_value(self, out)
    class(getter_t), intent(in) :: self
    integer, intent(out) :: out
    out = self%stored
  end subroutine get_value

  ! 具体过程 B：第 2 个哑元是【过程】哑元（合并哑元表里的 procedure）。
  subroutine get_array(self, cb)
    class(getter_t), intent(in) :: self
    procedure(cb_iface) :: cb
    call cb(self%stored, 1, 1)
  end subroutine get_array

end module gap_cavau_variant_mod

program gap_cavau_variant_prog
  ! ONLY 导入类型：名字 get_value 仍然只以「工程过程名」的身份存在于
  ! unit_names 里，本 PROGRAM 又把它声明成一个 INTEGER 实体（宿主变量）。
  use gap_cavau_variant_mod, only: getter_t
  implicit none

  type(getter_t) :: g
  integer :: get_value

  get_value = 0
  call go()

  if (get_value == 13) then
     print '(A)', 'PASS: grandchild host variable reaches a type-bound generic actual'
  else
     print '(A,I0)', 'FAIL: ', get_value
  end if

contains

  subroutine go()
    call inner()
  end subroutine go

  ! 最内层：get_value 解析到【两跳之外】的 PROGRAM 局部实体。
  subroutine inner()
    call g%get(get_value)
  end subroutine inner

end program gap_cavau_variant_prog
