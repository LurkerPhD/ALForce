! gap_optional_pointer_dummy_assoc.f90
!
! 症状(BUILD_FAIL, 016-json-fortran 全 C++ 构建, json_value_module.cpp:4102,4108):
!   一个 **同时 OPTIONAL 且 POINTER** 的哑元在体内被**指针赋值**(`p => tmp`),
!   生成的 C++ 里该名字**从未声明**, 直接裸用:
!
!     void F2C_ABI_MODULE(json_value_module, json_create_by_path)(void* _p_p, ...) {
!         // Restore typed references from void*
!                                      ← p 的还原语句整条缺失
!         ...
!         if (present_(_p_p)) {
!             p.bind_ptr(tmp);          // error: 'p' was not declared in this scope
!         }
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   subroutine json_create_by_path(json, me, path, p, found, was_created):
!     type(json_value),pointer,intent(out),optional :: p     (:6802)
!     if (present(p)) nullify(p)                            (:6813)
!     ...
!     if (present(p)) p => tmp                              (:6822, :6827)
!   baseline 里 4102 与 4108 各一条 error, 共 2 条(两处 `p => tmp`)。
!
! 根因(语义权威): src/abi/calling.py 的 _emit_scalar_derefs —— 前厅(void*-槽位
!   → 有类型对象的还原)是**唯一**决定体内有哪些名字的地方。它对 OPTIONAL 标量
!   哑元**整条跳过**还原语句("Skip unconditional deref for OPTIONAL scalar
!   params — they may be nullptr.  The deref happens inline where needed.")。
!   对**普通标量**这条成立: 取值与赋值都改写成就地解引用
!   `(*static_cast<T*>(_p_x))`, 不依赖名字。但**标量描述符**哑元
!   (`f2c::scalar_ptr<T>` — POINTER/ALLOCATABLE 对象; `f2c::fortran_char` —
!   延迟长度 CHARACTER)的取值**就是** ABI 对象本身, 它自己的操作
!   (`p => t`、`ALLOCATE(d)`、`DEALLOCATE(d)`)在降级层是**按名字**拼的
!   (stmt_hir._own_module_ref_or_ident / stmt_hir._alloc_target_ref), 改写不成
!   就地解引用 —— 于是"名字从没被声明过"。这**不是**指针赋值的局部缺陷:
!   同一条跳过规则曾让 `nullify(p)` 裸名(round 11, 已在 nullify 侧就地改写),
!   如今又从指针赋值这条路径复现; 同一族还有可选 ALLOCATABLE 的
!   `d.resize()` / `d.deallocate()`、可选延迟长度 CHARACTER 指针的 `e = &str`。
!   把描述符哑元按与前厅**非** optional 描述符完全相同的写法绑成具名引用,
!   一次性覆盖整族; 每次使用仍在 `present_(_p_x)` 的守卫之内。
!
!   同一条"标量描述符不是值"的判据还管着前厅的另一半: INTENT(IN) 的
!   **按值 const 拷贝**。对普通标量那是被度量过的优化(见 _emit_scalar_derefs
!   的注释), 但对描述符是错的 —— 拷贝要**真读**调用方的内存, 而缺席的
!   OPTIONAL 实参(空槽)没有内存可读。修根因时必须两处一起改; 那一半由既有
!   用例 gap_generic_arity_optional_variant 的缺席臂钉住(改一半会让它
!   SEGV, 实测已复现并已修回)。
!
!   判别轴 = 哑元同时满足 **OPTIONAL** 且为**标量描述符**。三种形态实测
!   (alforce, 同一前厅逐个改):
!
!     type(node), pointer            :: p ; p => tmp   → scalar_ptr& p = ...  OK
!     integer, pointer, optional     :: p ; p => tmp   → 裸 `p.bind_ptr(tmp)` FAIL
!     integer, allocatable, optional :: d ; allocate(d)→ 裸 `d.resize()`      FAIL
!     integer,         optional, intent(inout) :: x ; x = 42
!                                                      → (*static_cast<T*>(_p_x)) = 42;  OK
!
! 本案例钉住报告的形态(可选 POINTER 哑元的**关联**), 并带一条**对照臂**:
! 同样形状但**非** optional 的裸 POINTER 哑元 —— 今天就能编过、能跑对,
! 所以绿/红只由"OPTIONAL 与 POINTER 同时成立"这一根因决定。
!
! 自检: error_cnt 必须为 0, 且打印 'PASS'、退出码 0。

module gap_optptr_assoc_mod
  implicit none
  private
  public :: create_by_path, attach_bare, node

  type :: node
    integer :: v = 0
  end type node

contains

  subroutine create_by_path(p)
    !! 红臂形态: OPTIONAL 且 POINTER 的哑元, 体内被关联 (语料 json_create_by_path)
    implicit none
    type(node), pointer, intent(out), optional :: p

    type(node), pointer :: tmp

    ! 与语料同一顺序: 先按 present 解关联, 再按 present 关联
    if (present(p)) nullify(p)

    allocate(tmp)
    tmp%v = 42

    if (present(p)) p => tmp

  end subroutine create_by_path

  subroutine attach_bare(p)
    !! 对照臂: 同样形状, 但**非** optional 的裸 POINTER 哑元 —— 今天正常
    implicit none
    type(node), pointer, intent(out) :: p

    type(node), pointer :: tmp

    allocate(tmp)
    tmp%v = 7

    p => tmp

  end subroutine attach_bare

end module gap_optptr_assoc_mod


program gap_optional_pointer_dummy_assoc
  use gap_optptr_assoc_mod, only: create_by_path, attach_bare, node
  implicit none

  type(node), pointer :: q
  type(node), pointer :: r
  integer :: error_cnt

  error_cnt = 0
  nullify(q)
  nullify(r)

  ! ---- 红臂: 带实参调用 —— 关联必须透过调用方的指针可见 ----
  call create_by_path(q)
  if (.not. associated(q)) then
    print '(A)', 'FAIL: create_by_path left the actual argument disassociated'
    error_cnt = error_cnt + 1
  else if (q%v /= 42) then
    print '(A,I0)', 'FAIL: create_by_path shared the wrong target, v=', q%v
    error_cnt = error_cnt + 1
  else
    print '(A,I0)', 'PASS: create_by_path, q%v=', q%v
  end if

  ! ---- 缺席臂: 不带实参调用, 不得触碰 ----
  call create_by_path()
  print '(A)', 'PASS: absent optional pointer dummy is not touched'

  ! ---- 对照臂: 非 optional 的裸 POINTER 哑元 ----
  call attach_bare(r)
  if (.not. associated(r)) then
    print '(A)', 'FAIL: control attach_bare left the argument disassociated'
    error_cnt = error_cnt + 1
  else if (r%v /= 7) then
    print '(A,I0)', 'FAIL: control attach_bare shared the wrong target, v=', r%v
    error_cnt = error_cnt + 1
  else
    print '(A,I0)', 'PASS: control attach_bare, r%v=', r%v
  end if

  print '(A,I0)', 'error_cnt=', error_cnt
  if (error_cnt == 0) print '(A)', 'PASS'

end program gap_optional_pointer_dummy_assoc
