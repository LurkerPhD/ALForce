! gap_recursive_contains_lambda_mutual.f90
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   CONTAINS 内部子程序互相引用, 构成调用环 —— 与
!   gap_recursive_contains_lambda(直递归) 同一族, 但判别轴的另一面。
!
! 失败模式(与主案例同一根因): CONTAINS 子程序被降级成 `auto` lambda。
!   - 主案例的环是**自环**(子程序直接调自己) ⇒
!       error: use of 'add_up' before deduction of 'auto'
!   - 本变体的环是**二元环**(两个子程序互相调用, 谁都不直接调自己)。`auto`
!     lambda 的名字必须在它自己的初始化式里已知, 而环上谁都无法先满足对方,
!     重排声明也消不掉这个环 ⇒ 环成员(以及被环拖住次序的调用者)在引用点
!     尚未声明, 报 "was not declared in this scope"。具体报哪个名字取决于
!     缺的是哪一半(环检测还是环外排序), 本案例三层都覆盖, 见下。
!
! 判别轴(已实测): 环**是否经过兄弟**。一个"扫子程序体里有没有直接自调用"
!   的代理修复(把"自递归"理解成"体内出现自己的名字")在本变体上当场失败 ——
!   两个环成员体内都没有自己的名字。
!   同一判别轴还排除"按 RECURSIVE 前缀决定"的代理修复: 本变体两个子程序
!   **都没有** RECURSIVE 前缀, 而 gfortran 接受它(实测: 间接递归不需要
!   RECURSIVE, 只有直接自引用才需要 —— `call p` / `call q` 互相调用且都不带
!   前缀时 gfortran 编译通过)。因此前缀是**不完整的见证**, 调用图才是权威。
!
! 第三个判别轴(环外调用者): 宿主调用的 `outer_step` 与 `mid_step` **都不在环里**,
!   它们只是把调用链引到环成员 `even_step`。只把环成员的名字提前绑定还不够 ——
!   环一存在, 拓扑排序若就此停摆并把"环成员之外的全部"按源码顺序排在后面,
!   `outer_step` 就会被排到它要调用的 `mid_step` **之前**(`mid_step` 不递归,
!   没有提前声明):
!       error: 'mid_step' was not declared in this scope
!   把已提前绑定名字的环成员当作"已满足", 环外的调用者才能继续排出正确顺序。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 环成员未声明 / 环外调用者次序颠倒)

module gap_recursive_contains_lambda_mutual_m
  implicit none

contains

  ! 宿主过程 —— 调用环外的一层包装, 包装再进环。
  subroutine host(n, total)
    integer, intent(in) :: n
    integer, intent(out) :: total

    total = 0
    if (n > 0) then
      call outer_step(n)
    end if

  contains

    ! 环外调用者: 自己不递归, 只把调用链引向环成员。
    subroutine outer_step(i)
      integer, intent(in) :: i
      call mid_step(i)
    end subroutine outer_step

    ! 环外调用者的下一跳: 同样不递归, 直接调用环成员。
    subroutine mid_step(i)
      integer, intent(in) :: i
      call even_step(i)
    end subroutine mid_step

    ! 二元环的两端: 普通标量哑元, 写宿主哑元, 谁都不直接调自己,
    ! 而且都**没有** RECURSIVE 前缀。
    subroutine even_step(i)
      integer, intent(in) :: i
      if (i <= 0) return
      total = total + i
      call odd_step(i - 1)
    end subroutine even_step

    subroutine odd_step(i)
      integer, intent(in) :: i
      if (i <= 0) return
      call even_step(i - 1)
    end subroutine odd_step

  end subroutine host

end module gap_recursive_contains_lambda_mutual_m


program gap_recursive_contains_lambda_mutual
  use gap_recursive_contains_lambda_mutual_m
  implicit none

  integer :: total

  call host(6, total)

  write(6, '(a,i0)') 'total=', total
  if (total == 12) then
    write(6, '(a)') 'PASS'
  else
    write(6, '(a)') 'FAIL'
  end if
end program gap_recursive_contains_lambda_mutual
