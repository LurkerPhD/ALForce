! gap_component_pointer_target_raw — 组件的指针赋值把 ABI 的 void* 直接存进描述符组件
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   `a%next => b`(a、b 都是**指针哑元**, 组件 next 是派生类型的指针组件)
!   在生成代码里被当成"过程指针组件"处理, 把 ABI 形参的 `void*` **原样**存进
!   了 `f2c::scalar_ptr<node>` 组件:
!
!     void F2C_ABI_MODULE(gap_comp_ptr_mod, link)(void* _p_a, void* _p_b) {
!         f2c::scalar_ptr<node>& a = *static_cast<f2c::scalar_ptr<node>*>(_p_a);
!         f2c::scalar_ptr<node>& b = *static_cast<f2c::scalar_ptr<node>*>(_p_b);
!         a->next = _p_b;                     // ← 应为 a->next = b;
!     }
!
!     error: invalid conversion from 'void*' to 'node*' [-fpermissive]
!
!   语料里 25 条(集中在 `json_value_module.cpp` 的
!   `json_value_create`/`json_value_move_pointer` 一族), 例如
!   `from%parent => p`。`json_file_module.cpp` 里同类位置也是这一族的一部分。
!
! 根因(语义权威): `_lower_hir_pointer_assign`(src/lowering/stmt_hir.py)在
!   发现 LHS 是**数据引用**(`stmt.pointer_target is not None`)时, 一律转交
!   `_lower_member_ptr_assign`, 而后者假定"涉及的组件是**过程指针组件**
!   (procedure pointer component), 其 C++ 表示是 ABI 的不透明 `void*`"。
!   这个假定对过程指针成立, 但对**数据指针组件**(`type(t), pointer :: comp`)
!   不成立 —— 后者的 C++ 表示是与裸指针一致的 `f2c::scalar_ptr<T>` 描述符,
!   赋值就是把 RHS 那个指针的值拷进描述符。判据是**组件的语义种类**
!   (过程指针 vs 数据指针), 而不是"LHS 是不是数据引用"。
!   注意 RHS 侧: `_lower_proc_pointer_value` 对**哑元**返回
!   `wrap_proc_pointer_target(...)`(过程指针的取值方式), 对数据指针哑元
!   应取的是它自己的描述符。
!
! 判别轴: LHS 必须是**指针哑元的指针组件**(`a%next`), RHS 是**指针哑元**
!   (`b`)—— 这样才同时踩中"MemberAccess 当过程指针组件"与"哑元当过程指针
!   取值"两条假定。对照: 同一模块里 `p => p%next`(组件作右值)与本案例是
!   **两个**缺陷 —— 见 `gap_pointer_component_assign`, 它各自独立失败。
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   `json_value_move_pointer` 的 `to%p => from%p`, `json_value_add_child`
!   一族的 `new%parent => c%parent`。
!
! Fortran:  PASS (gfortran i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 唯一一条 error:
!            invalid conversion from 'void*' to 'node*')

module gap_comp_ptr_mod
  implicit none

  type :: node
    integer :: value = 0
    type(node), pointer :: next => null()
  end type node

contains

  ! 数据指针组件的指针赋值: a%next => b, 两边都是指针哑元。
  subroutine link(a, b)
    type(node), pointer :: a
    type(node), pointer :: b
    a%next => b
  end subroutine link

end module gap_comp_ptr_mod

program gap_component_pointer_target_raw
  use gap_comp_ptr_mod
  implicit none
  type(node), pointer :: p, q

  allocate(p)
  allocate(q)
  p%value = 1
  q%value = 2
  call link(p, q)

  if (associated(p%next)) then
    if (p%next%value == 2) then
      write(*,'(A)') 'gap_component_pointer_target_raw: PASS'
    else
      write(*,'(A)') 'gap_component_pointer_target_raw: FAIL value'
      call exit(1)
    end if
  else
    write(*,'(A)') 'gap_component_pointer_target_raw: FAIL not associated'
    call exit(1)
  end if
end program gap_component_pointer_target_raw
