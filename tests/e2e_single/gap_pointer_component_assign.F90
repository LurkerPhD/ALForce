! gap_pointer_component_assign — 派生类型的**指针组件**被当成普通对象读值
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   `p => p%next`(指针赋值的右值是**组件的指针组件**)与
!   `associated(p, p%next)`(两实参, 其一为组件的指针组件)在生成代码里都把
!   `p%next` 当成了**被指向的对象**而不是**指针本身**:
!
!     f2c::scalar_ptr<node> w;
!     w = &w->next;                                   // ← 取的是组件对象的地址
!     ...  f2c::associated(p, p->next);               // ← 第二实参是描述符, 不是指针值
!
!   于是编译不过(`json_value_module.cpp` 的 `destroy` 家族占最大一头):
!     error: no match for 'operator=' (operand types are
!            'f2c::scalar_ptr<json_value>' and 'f2c::scalar_ptr<json_value>*')   (37)
!     error: no match for 'operator=' (operand types are
!            'f2c::scalar_ptr<json_value>' and 'const f2c::scalar_ptr<json_value>*') (13)
!     error: no matching function for call to
!            'associated(f2c::scalar_ptr<json_value>&, f2c::scalar_ptr<json_value>&)' (27)
!
! 根因(语义权威): 派生类型的指针组件的 C++ 表示是**描述符**
!   (`f2c::scalar_ptr<T>` —— 见 src/runtime/f2c_scalar_ptr.h 与生成的
!   `struct node { f2c::scalar_ptr<node> next; }`)。因此 Fortran 里
!   `p%next` 作为指针使用(`q => p%next` 的右值 / `associated(p, p%next)`
!   的 TARGET 实参)时, 该表达式的**值就是那个描述符**, 不是 `&描述符`,
!   也不是它指向的对象。
!   `_lower_hir_pointer_assign`(src/lowering/stmt_hir.py)走到最后那条
!   fallback 分支时对右值一律套 `CppAddrOf`, 而 `_fallback_ptr_assign`
!   只对 `HirVariable` 判定过 tsym.is_f90_pointer; 组件引用不是
!   HirVariable, 判定从未发生。两实参 `associated` 同理: 运行期只有
!   `associated(const scalar_ptr<T>&, T&)`(TARGET 为**被指向对象**),
!   没有"两个指针"的那一支, 而 Fortran 标准(F2018 16.9.160)
!   允许 TARGET 本身是指针。
!
! 判别轴: 指针赋值的右值 / associated 的第二实参必须是**组件的指针组件**
!   (`p%next`), 而不是裸指针哑元 —— 裸哑元走的是
!   `tsym.is_f90_pointer` 那条正确分支(`tsym.cpp_name` 拼 `p = q`)。
!   本 fixture 把这点压到最小: 一个模块、一个组件为 POINTER 的派生类型、
!   两个子程序(遍历链表的 `w => w%next` / 两实参 `associated(p, p%next)`)。
!   注: 第三个同族症状(`obj%comp => value` 被降成过程指针赋值,
!   即 `_lower_member_ptr_assign` 的假设)不在本案例内 —— 本案例
!   用 `allocate(p%next)` 建链, 不写组件到组件的指针赋值。
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   —— `json_value_destroy` 的
!     `child => p%children` / `circular = (associated(p%children) .and. &
!                                        associated(p%children,child))`
!   与 `json_value_move_pointer` 的 `to%p => from%p` 一族。
!
! Fortran:  PASS (gfortran i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— `w = &w->next;` 与
!            `associated(p, p->next)` 各一条 error, 无其它杂音)

module gap_ptr_comp_mod
  implicit none

  type :: node
    integer :: value = 0
    type(node), pointer :: next => null()
  end type node

contains

  ! 指针赋值的右值是**组件的指针组件**: w => w%next
  subroutine advance(p, steps)
    type(node), pointer :: p
    type(node), pointer :: w
    integer, intent(out) :: steps
    w => p
    steps = 0
    do while (associated(w))
      w => w%next
      steps = steps + 1
    end do
  end subroutine advance

  ! 两实参 associated, 第二实参是组件的指针组件: associated(p, p%next)
  subroutine next_is_self(p, ok)
    type(node), pointer :: p
    logical, intent(out) :: ok
    ok = associated(p, p%next)
  end subroutine next_is_self

end module gap_ptr_comp_mod

program gap_pointer_component_assign
  use gap_ptr_comp_mod
  implicit none
  type(node), pointer :: p
  integer :: steps
  logical :: ok

  allocate(p)
  allocate(p%next)
  allocate(p%next%next)
  p%value = 1
  p%next%value = 2
  p%next%next%value = 3

  call advance(p, steps)
  call next_is_self(p, ok)

  if (steps == 3 .and. .not. ok) then
    write(*,'(A)') 'gap_pointer_component_assign: PASS'
  else
    write(*,'(A,I0,L2)') 'gap_pointer_component_assign: FAIL steps=', steps, ok
    call exit(1)
  end if
end program gap_pointer_component_assign
