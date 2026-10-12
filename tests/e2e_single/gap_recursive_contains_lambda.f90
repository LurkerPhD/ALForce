! gap_recursive_contains_lambda.f90
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   subroutine json_traverse(json,p,traverse_callback)      (F90:9759)
!     type(json_value),pointer,intent(in) :: p
!     ...
!     call traverse(p)                                      ! 宿主调用子过程
!   contains
!     recursive subroutine traverse(p)                      (F90:9817)
!       type(json_value),pointer,intent(in) :: p
!       ...
!       call traverse(element)                              ! ★ 子过程自递归
!       ...
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran round 16,
! f2c_log/baseline.log, HEAD f85bca67 —— 本轮 70 error / 5 TU):
!   CONTAINS 子过程被降级成 **非递归的 C++ lambda**(`auto traverse = [&](...)`),
!   而子过程体里的自递归调用被原样转发(vector`traverse(...)`) ⇒ g++ 以
!   "使用发生在推导出自身类型之前" 拒绝:
!
!     auto traverse = [&](void* _p_p) {
!         ...
!         traverse(f2c::descriptor_object(element));      // ✗ 尚未推导出 auto
!     };
!        error: use of 'traverse' before deduction of 'auto'
!     (生产原文 cpp_candidates/src/json_value_module.cpp:7189;
!      同族另一处 :1518/:1569 是 check_if_valid, 由变体案例覆盖)
!
! 归因: 【潜伏缺陷逐层解除遮蔽】, 不是回归, 也不是 benchmark 浮点噪声。
!   - 纯编译期失败, benchmark 根本没跑 ⇒ 派工单里"跨编译器浮点噪声被 benchmark
!     放大"那一支可以排除。
!   - 全 C++ sweep 直到 `7ca4eae2`(ALLOCATE char-selector 解析)之后才第一次
!     真正编起 json_value_module.F90; 递归 CONTAINS 这一构造此前从未被编译过,
!     缺陷因此无从暴露(判据: 该 stem 此前不是"转换结果变坏", 而是从未编过)。
!
! 根因(语义权威): 一个 `recursive` 的内部过程, 在 C++ 里没有任何自动推导
!   lambda 能表达自递归 —— `auto f = [&](...){ f(...); };` 按 C++ 规则永远
!   不合法, 因为 `auto` 的类型推导要求初始化式完成时已确定类型, 而 lambda 体
!   内对自身的引用要求类型已知。**本单元自己的 HIR 就带着"该过程是 recursive"
!   这一事实**(源里的 RECURSIVE 前缀是权威), 降级 CONTAINS 子过程时应当据此
!   选择可递归的表示, 而不是无条件发 `auto` lambda。
!
! 判别轴(已实测): 子过程**自递归**。
!   - 同一 CONTAINS 组内**非递归**的子过程互调(前向引用)已可编译 —— 降级器会
!     按调用顺序重排 lambda 声明; 递归是重排消不掉的环, 因此单独成一个根因。
!   - 宿主过程的递归(模块过程本体)正常, 生成的是 `F2C_ABI_MODULE(...)` 函数,
!     本案例的触发点只在 CONTAINS 子过程被降级成 lambda 时。
!   - 形状: 直递归子过程带 **POINTER 哑元**(↔ traverse 的 `p`), 累加量是
!     宿主哑元(↔ `json`), 递归实参是结构成员(↔ `p%next`)。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— use of 'add_up' before deduction of 'auto')

module gap_recursive_contains_lambda_m
  implicit none

  type :: node
    integer :: payload = 0
    type(node), pointer :: next => null()
  end type node

contains

  ! 宿主过程 —— json_traverse 形状: 一个宿主哑元(累加量) + 一个指针哑元,
  ! 体内调用 CONTAINS 子过程; 真正递归的是子过程自己。
  subroutine sum_list(head, total)
    type(node), pointer, intent(in) :: head
    integer, intent(out) :: total

    total = 0
    call add_up(head)

  contains

    ! recursive 内部过程 —— 触发点: 自递归 + 指针哑元 + 结构成员实参。
    recursive subroutine add_up(p)
      type(node), pointer, intent(in) :: p
      if (.not. associated(p)) return
      total = total + p%payload
      call add_up(p%next)
    end subroutine add_up

  end subroutine sum_list

end module gap_recursive_contains_lambda_m


program gap_recursive_contains_lambda
  use gap_recursive_contains_lambda_m
  implicit none

  type(node), pointer :: a, b, c
  integer :: total

  allocate(a); allocate(b); allocate(c)
  a%payload = 1
  b%payload = 2
  c%payload = 3
  a%next => b
  b%next => c
  c%next => null()

  call sum_list(a, total)

  write(6, '(a,i0)') 'total=', total
  if (total == 6) then
    write(6, '(a)') 'PASS'
  else
    write(6, '(a)') 'FAIL'
  end if
end program gap_recursive_contains_lambda
