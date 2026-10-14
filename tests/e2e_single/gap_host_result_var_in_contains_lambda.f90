! gap_host_result_var_in_contains_lambda — a CONTAINS child that references its
! HOST FUNCTION's RESULT VARIABLE.
!
! 症状(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran/f2c_log/baseline.log,
! 2026-10-14 13:27, 59 stem 全 C++ 混合构建, round 21):
!
!   src/json_value_module.cpp:1386 (`is_child_of = f2c::associated(p, p2);`,
!   源 json_value_module.F90:2967 —— `function json_value_is_child_of(...)
!   result(is_child_of)` 的 CONTAINS 子过程 is_child_of_callback 里写宿主函数的结果变量)
!     ⇒ error: ‘is_child_of’ was not declared in this scope
!
! 根因(语义权威 = 宿主单元的作用域, 不是 lambda 捕获清单):
! CONTAINS 子过程被降级成 C++ lambda`[&]`。宿主 FUNCTION 的结果变量在生成的
! C++ 里**不是**它的 Fortran 名字 —— 声明/prologue/整个变量读都叫
! `_ret_<函数名>_`(由 `_ret_var_name` 映射, 见 src/lowering/expr_hir.py)。
! 但 lambda 体里对它的**引用**发的是 Fortran 原名(未转义), 而 `[&]` 只捕获
! **外层作用域里存在的那个标识符** —— 外层根本没有 `is_child_of` 这个名字,
! 于是既不捕获也不声明。
!
! 判别轴 = **被引用的是"宿主 FUNCTION 的结果变量"**(即与宿主单元同名、且宿主
! 是 FUNCTION 的那个实体), 而不是宿主的普通局部/哑元。宿主哑元在 lambda 体里
! 引用是**对**的(见下方的 host_in 对照) —— 所以这不是"lambda 捕获整体坏了",
! 而是"结果变量这条重命名路径没走进引用端"。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — ‘<result var>’ was not declared in this scope)

module gap_hrv_m
  implicit none
contains

  ! 语料 :1386 的形状: 宿主 function 的结果变量, 被 CONTAINS 子过程写入。
  function find_it(p1, p2, probe) result(found)
    implicit none
    integer,intent(in) :: p1, p2, probe
    logical            :: found

    found = .false.
    call scan_it(p1, p2, probe)

    ! 对照: 宿主**哑元**在同一个 lambda 体里被引用是对的行为
    if (probe < 0) found = .false.

  contains

    ! 坏路径: 写宿主 FUNCTION 的结果变量 `found`(C++ 里是 `_ret_find_it_`)
    subroutine scan_it(a, b, pr)
      implicit none
      integer,intent(in) :: a, b, pr

      found = (a == b)
      if (pr < 0) found = .false.
    end subroutine scan_it

  end function find_it

  ! 同族的第二个落点: 宿主 function 的**CHARACTER 结果变量**。
  function tag_of(n) result(label)
    implicit none
    integer,intent(in) :: n
    character(len=:),allocatable :: label

    label = 'x'
    call set_tag(n, 3)

  contains

    subroutine set_tag(m, k)
      implicit none
      integer,intent(in) :: m, k
      label = 'v'
      if (m > k) label = 'big'
    end subroutine set_tag

  end function tag_of

end module gap_hrv_m

program gap_host_result_var_in_contains_lambda
  use gap_hrv_m
  implicit none
  integer :: nbad

  nbad = 0
  if (.not. find_it(2, 2, 1)) nbad = nbad + 1
  if (find_it(2, 3, 1))       nbad = nbad + 1
  if (tag_of(5) /= 'big')        nbad = nbad + 1
  if (tag_of(1) /= 'v')          nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_host_result_var_in_contains_lambda
