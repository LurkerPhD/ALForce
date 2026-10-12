! gap_recursive_contains_lambda_variant.f90
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   subroutine json_check_if_valid(json,p,require_parent,is_valid)  (F90:约3010)
!     type(json_core),intent(inout) :: json
!     type(json_value),pointer,intent(in) :: p
!     logical,intent(out) :: is_valid
!     ...
!     call check_if_valid(p,.true.)                          ! 宿主调用子过程
!   contains
!     recursive subroutine check_if_valid(p,require_parent)  (F90:3063)
!       type(json_value),pointer,intent(in) :: p
!       logical,intent(in) :: require_parent
!       ...
!       if (associated(p%children)) then
!           ...
!           call check_if_valid(p%children,.true.)           ! ★ 子过程自递归
!       end if
!
! 失败模式(BUILD_FAIL, 同 round 16, f2c_log/baseline.log):
!     error: use of 'check_if_valid' before deduction of 'auto'
!     (cpp_candidates/src/json_value_module.cpp:1518 与 :1569)
!
! 与主案例 gap_recursive_contains_lambda 同一根因(recursive 的 CONTAINS
! 子过程被降级成 `auto` lambda, 而 `auto` 推导不出自递归类型), 本变体换的是
! **判别轴的另一面** —— 防止修复只针对主案例的形状:
!   * 子过程哑元是**普通标量**(INTEGER, 非 POINTER) —— 主案例是 POINTER;
!   * 被写的累加量是**宿主局部量**(↔ check_if_valid 里的 is_valid/error_msg
!     一类局部状态), 不是宿主哑元 —— 主案例是宿主哑元;
!   * 递归调用点在**宿主体内的 if 块**里, 且在 `if (...) then` 之后紧跟的
!     递归之前还有一层普通分支 —— 与生产的 `if (associated(...))` 同形。
!   一个按"指针 + 宿主哑元 + 结构成员实参"特判的代理修复会在本变体上当场失败。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— use of 'check' before deduction of 'auto')

module gap_recursive_contains_lambda_variant_m
  implicit none

contains

  ! 宿主过程 —— check_if_valid 形状: 标量哑元 + 宿主局部状态,
  ! 体内在 if 块里调用 CONTAINS 递归子过程。
  subroutine validate(n, depth, ok)
    integer, intent(in) :: n
    integer, intent(in) :: depth
    logical, intent(out) :: ok

    integer :: hits

    hits = 0
    if (n > 0) then
      call walk(1)
    end if
    ok = (hits == depth)

  contains

    ! recursive 内部过程 —— 标量哑元, 自递归, 写宿主局部量 hits。
    recursive subroutine walk(i)
      integer, intent(in) :: i
      if (i > n) return
      if (mod(i, 2) == 0) hits = hits + 1
      call walk(i + 1)
    end subroutine walk

  end subroutine validate

end module gap_recursive_contains_lambda_variant_m


program gap_recursive_contains_lambda_variant
  use gap_recursive_contains_lambda_variant_m
  implicit none

  logical :: ok

  call validate(6, 3, ok)
  write(6, '(a,l1)') 'ok=', ok
  if (ok) then
    write(6, '(a)') 'PASS'
  else
    write(6, '(a)') 'FAIL'
  end if
end program gap_recursive_contains_lambda_variant
