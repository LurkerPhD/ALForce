! gap_optional_pointer_dummy_untyped.f90
!
! 症状(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran baseline, round 11):
!   一个 **OPTIONAL 的 POINTER 哑元**在过程体内被**赋值**(`nullify(p)`),
!   生成的 C++ 里该名字**从未声明**, 直接裸用:
!
!     void __json_file_module_MOD_initialize_json_file(...) {
!         // Restore typed references from void*
!                                      ← p 的还原语句整条缺失
!         if (present_(_p_p)) {
!             ...
!             p = nullptr;              // error: 'p' was not declared in this scope
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!   function initialize_json_file(p, ..., nullify_pointer) result(file_object):
!     type(json_value),pointer,optional :: p              (:585)
!     if (present(p)) then
!         file_object%p => p
!         if (present(nullify_pointer)) then
!             if (nullify_pointer) nullify(p)             (:602)
!         else
!             nullify(p)                                  (:604)
!         end if
!     end if
!   baseline 里 json_file_module.cpp:106 与 :109 各一条 error, 共 2 条。
!
! 根因(语义权威): OPTIONAL 哑元的还原语句被**有意识地跳过** ——
!   src/abi/calling.py 的 _emit_scalar_derefs: "Skip unconditional deref for
!   OPTIONAL scalar params — they may be nullptr.  The deref happens inline
!   where needed."。对**普通标量**这条成立: 取用与赋值都改写成就地解引用
!   `(*static_cast<T*>(_p_x))`, 不需要名字。但 **POINTER** 哑元走的是
!   `f2c::scalar_ptr<T>` 容器, 且"就地"那条路径**没有为它实现** ——
!   nullify 降级成对裸名的赋值 `p = nullptr;`, 而名字既没还原也没声明。
!   (Fortran 侧 POINTER 哑元的 nullify 就是给**实际指针**赋值, 与普通标量的
!   INTENT 读写不是一回事。)
!
!   判别轴 = 哑元同时满足 **OPTIONAL** 且 **POINTER**, 并在体内被赋值。
!   实测对照(alforce, 同一形态逐个改):
!
!     integer, pointer           :: p ; nullify(p)              → scalar_ptr& p = ...  OK
!     integer, pointer, optional :: p ; nullify(p)              → 裸 `p = nullptr;`   FAIL
!     integer, pointer, optional :: p ; if(present(p)) nullify(p)→ 裸 `p = nullptr;`  FAIL
!     integer,         optional, intent(inout) :: x ; x = 42    → (*static_cast<T*>(_p_x)) = 42;  OK
!     integer, pointer, optional :: p ; 只用 present/associated → 不需要名字, OK
!
!   即: **非** optional 的 pointer 哑元正常还原(`f2c::scalar_ptr<f2c_i4>& p = ...`),
!   **非** pointer 的 optional 标量有就地路径, 只有二者同时成立时名字缺失。
!   修法由修复者定(AGENTS.md §5); 本案例把两种真实形态都钉住: 内建类型与
!   派生类型的 pointer 哑元(语料里是后者)。
!
! 生产周期: sweep round 11(build_jsonfortran baseline, 59 stem 全 C++ 混合
!   构建, HEAD ffd2089f)
!   失败: BUILD_FAIL — 4 TU FAILED / 123 error
!     src/json_file_module.cpp:106,109(本案例)
!
! 自检: error_cnt 必须为 0, 且打印 'PASS'、退出码 0。

module gap_optptr_mod
  implicit none
  private
  public :: clear_node, clear_int, node

  type :: node
    integer :: v = 0
  end type node

contains

  subroutine clear_node(p)
    !! OPTIONAL 的派生类型 POINTER 哑元 —— 语料里的形态
    implicit none
    type(node), pointer, optional :: p

    if (present(p)) nullify(p)

  end subroutine clear_node

  subroutine clear_int(p)
    !! OPTIONAL 的内建类型 POINTER 哑元
    implicit none
    integer, pointer, optional :: p

    if (present(p)) nullify(p)

  end subroutine clear_int

end module gap_optptr_mod


program gap_optional_pointer_dummy_untyped
  use gap_optptr_mod, only: clear_node, clear_int, node
  implicit none

  type(node), pointer :: q
  integer, pointer    :: r
  integer, target     :: v
  integer             :: error_cnt

  error_cnt = 0

  ! ---- 派生类型 pointer 哑元 ----
  allocate(q)
  q%v = 7
  print '(A,L1)', 'before: associated(q)=', associated(q)
  call clear_node(q)
  print '(A,L1)', 'after : associated(q)=', associated(q)
  if (associated(q)) then
    print '(A)', 'FAIL: clear_node did not nullify'
    error_cnt = error_cnt + 1
  else
    print '(A)', 'PASS: clear_node'
  end if

  ! ---- 内建类型 pointer 哑元 ----
  v = 5
  r => v
  print '(A,L1)', 'before: associated(r)=', associated(r)
  call clear_int(r)
  print '(A,L1)', 'after : associated(r)=', associated(r)
  if (associated(r)) then
    print '(A)', 'FAIL: clear_int did not nullify'
    error_cnt = error_cnt + 1
  else
    print '(A)', 'PASS: clear_int'
  end if

  ! ---- 哑元缺席时不得触碰 ----
  call clear_int()
  print '(A)', 'PASS: absent dummy is a no-op'

  print '(A,I0)', 'error_cnt=', error_cnt
  if (error_cnt == 0) print '(A)', 'PASS'

end program gap_optional_pointer_dummy_untyped
