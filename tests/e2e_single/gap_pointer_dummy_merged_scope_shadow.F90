! gap_pointer_dummy_merged_scope_shadow — 指针哑元被同名非指针哑元顶掉
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   src/json_value_module.cpp 里大量函数体把派生类型指针哑元
!   (`type(json_value),pointer :: p`) 还原成了**普通引用**
!   `json_value& p = *static_cast<json_value*>(_p_p);` —— 而 ABI 上传的是
!   `f2c::scalar_ptr<json_value>` 描述符。于是后续的 `p = nullptr` /
!   `p.resize()` / `p->next` / `associated(p)` 全部编译不过:
!     error: no match for 'operator=' (operand types are 'json_value' and 'std::nullptr_t')   (88)
!     error: no matching function for call to 'associated(json_value&)'                      (64)
!     error: no matching function for call to 'associated(const json_value&)'                (12)
!     error: no match for 'operator=' (... 'json_value' and 'f2c::scalar_ptr<json_value>*')  (28)
!     error: 'struct json_value' has no member named 'resize'/'deallocate'
!     error: invalid conversion from 'void*' to 'json_value*'                                (28)
!   连同 53 个 jf_test_*.cpp 与 json_file_module.cpp, 占 baseline.log 的多数错误行。
!
! 根因(语义权威): `DeclResolutionPass._wrap_f90_pointer_types`
!   (src/passes/decl_resolution.py) 遍历的是 **合并视图** `gs.items()`
!   —— `ScopedSymbolTable.items()` 走 `_merged()`, 把所有 unit 的 scope 依次
!   `update()` 进一个 dict, **后面的 scope 覆盖前面的**。于是一个名字在多个
!   unit 里各有一份声明时, 只有"最后一个 unit 的那一份"HirSymbol 会被就地
!   改写成 `scalar_ptr<T>`; 其余 unit 的符号仍是裸值类型, 但它们才是各自
!   unit lowering 时查到的那一个。声明与使用遂描述了不同的对象。
!   (同一个文件里的 `_wrap_scalar_allocatable_types` 特意改用
!    `items_each_scope()` 并留了注释记录这一类"合并视图只改一份"的坑;
!    `_wrap_f90_pointer_types` 没有跟上。)
!
! 判别轴: 需要 **同一个名字** 在不同 unit 里既是指针哑元、又是(或只是)
!   非指针对象。本 fixture 把它压到最小: 一个 module、两个子程序, 都叫 `p`,
!   指针那个先声明, 非指针那个后声明 —— 合并视图的"后覆盖前"让
!   **非指针那一份**赢得合并, 指针那一份就永远不会被改写。
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   —— 该模块有 160 处 `:: p` 声明, 其中 pointer 与 intent(in)/intent(out)
!   的同名哑元交织 (如 json_value_create/`p` 指针、
!   json_get_next/`p` intent(in) 指针... ), 因此大面积命中。
!
! 注意(时序): 这个缺陷长期存在但此前被 **H008 门** 遮住 ——
!   json_value_module.F90 里 `allocate(character(kind=CK,len=max(...))::buf)`
!   (json_value_module.F90:6613) 在 7ca4eae2 修好 ALLOCATE char-selector
!   解析之前会解析失败, 该文件整个不转换(unit WRITE_IT H008), 缺陷无从暴露。
!   7ca4eae2 让该文件可转换后, 缺陷才在整批全 C++ 的构建里现形。
!
! Fortran:  PASS (gfortran i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 生成 `node& p = *static_cast<node*>(_p_p);`
!           然后 `p = nullptr;` / `p.resize();` 编译不过)

module gap_ptr_scope_mod
  implicit none

  type :: node
    integer :: x = 0
    type(node), pointer :: next => null()
  end type node

contains

  ! 指针哑元 p —— 先声明, 所以会被合并视图里后面的同名符号顶掉。
  subroutine set_ptr(p)
    type(node), pointer :: p
    nullify(p)
    allocate(p)
    p%x = 42
  end subroutine set_ptr

  ! 同名、非指针的哑元 p —— 后声明, 赢得合并视图。
  subroutine get_val(p, v)
    type(node), intent(in) :: p
    integer, intent(out) :: v
    v = p%x
  end subroutine get_val

end module gap_ptr_scope_mod

program gap_pointer_dummy_merged_scope_shadow
  use gap_ptr_scope_mod
  implicit none
  type(node), pointer :: q
  type(node) :: n
  integer :: v

  call set_ptr(q)
  n%x = 7
  call get_val(n, v)

  if (q%x == 42 .and. v == 7) then
    write(*,'(A)') 'gap_pointer_dummy_merged_scope_shadow: PASS (42, 7)'
  else
    write(*,'(A,I0,A,I0,A)') 'gap_pointer_dummy_merged_scope_shadow: FAIL (', &
      q%x, ', ', v, ')'
    call exit(1)
  end if

  deallocate(q)
end program gap_pointer_dummy_merged_scope_shadow
