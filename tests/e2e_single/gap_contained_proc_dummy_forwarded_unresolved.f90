! gap_contained_proc_dummy_forwarded_unresolved.f90
!   一个 procedure(iface) 哑元被【CONTAINS 内的子程序】引用时，名字解析不到：
!   生成代码里该名字被拼成【过程拼写】（emit_abi_func_name，模块过程加 `_`，
!   且不认 `_p_` 参数槽），而它其实只是本过程的 `void*` 参数槽
!   （`_p_<name>`）。g++ 报：
!       'name_' was not declared in this scope; did you mean '_p_<name>'?
!   同一机制也让「把 contained 过程名当实参传给带过程哑元的过程」失败：
!       reinterpret_cast<void*>(&count_cb_)     ← 任何模块都不定义这个符号
!
! 来源: benchmark/016-json-fortran/json-fortran/
!   src/json_value_module.F90:9803
!       subroutine json_traverse(json,p,traverse_callback)
!           procedure(json_traverse_callback_func) :: traverse_callback
!           if (.not. json%exception_thrown) call traverse(p)
!         contains
!           subroutine traverse(p)                 ← CONTAINS 内引用宿主哑元
!               call traverse_callback(json,p,finished)     line 9830
!   src/json_value_module.F90:2953,6040 同类：把 contained 过程名当实参
!       call json%traverse(p1%children,is_child_of_callback)
!       call json%traverse(p,duplicate_key_func)
!
! 生产周期: sweep round 6（build_jsonfortran baseline，59 stem 全 C++ 混合构建）
!   失败: BUILD_FAIL — 6 TU FAILED / 160 error
!     src/json_value_module.cpp:7161   'traverse_callback_'   ← 本案例复现的第 1 支
!     src/json_value_module.cpp:1394   'is_child_of_callback_'  ┐
!     src/json_value_module.cpp:3804   'duplicate_key_func_'     ┘ 第 2 支（同一机制的
!                                       实参侧：contained 过程名当代码地址传出）
!   同一机制在 jf_test_12 / json_value_module 里还有一批「过程名不带参数槽」的
!   实例：'get_3d_from_array_' / 'get_string_lengths_' / 'get_int_from_array_' /
!   'get_real_from_array_' / 'get_logical_from_array_' / 'get_chars_from_array_'
!   （它们都是【被引用的裸过程名】，而不是 `procedure(iface)` 哑元）。
!
! 归因: 【不是】reconvert 回归，也【不是】跨编译器浮点噪声 —— 这是编译期
!   BUILD_FAIL，baseline 里没有任何 benchmark DIFF。
!
! 根因（实测）: 过程哑元在生成代码里的【参数槽拼写】与【引用点拼写】不一致。
!   ABI 用一个名字调用它（槽 `_p_<name>`），另一个名字引用它（过程拼写
!   `<name>_`）。实测（本案例，只读跑流水线 + g++ 复算，未改 src/）：
!     生成  F2C_ABI_PROC(traverse_callback)(f2c_arg(x), &finished);
!           ^^^ F2C_ABI_PROC(name) = name##_  ⇒ 引用成 traverse_callback_
!           而该过程的参数是 `void* _p_traverse_callback`（引用点够不到）
!     生成  F2C_ABI_MODULE(mod, do_traverse)(f2c_arg(f2c_i4(7)),
!                                            reinterpret_cast<void*>(&count_cb_));
!           ^^^ contained 过程名当代码地址传出，同样拼成 count_cb_
!     g++   'traverse_callback_' was not declared in this scope;
!              did you mean '_p_traverse_cb'?
!           'count_cb_' was not declared in this scope; did you mean 'count_cb'?
!   判别轴 = 引用点解析不到该名字时【回退到过程拼写】，而正确形态是这个槽/
!   这个闭包/这个过程在被引用处【就是可见的实体】。
!
! 边界（对照，均已实测）:
!   * 过程哑元【直接在本过程体里被调用】（不在 CONTAINS 内）⇒ 正确：
!       生成 `F2C_ABI_PROC(trav_cb)(...)` 的同族形态在这里是可解析的。
!   * contained 过程名当作【普通数据实参】传给非过程哑元 ⇒ 与本案无关
!     （已有案例覆盖：gap_generic_sibling_proc_dummy_scalar_actual）。
!   * 结论：触发条件经本案例收敛为「在 contained 子程序（或更外层 unit）里
!     引用过程名 / 传递 contained 过程名」这一形态。
!
! 语义权威: 引用点对「过程哑元 / 宿主过程名」指向的实体是唯一的 —— 哑元由
!   `procedure(iface) :: name` 声明（F2018 R1512），其值就是宿主过程入口；
!   生成代码必须让【一个】实体名在引用点可见，而不是在槽拼写与过程拼写之间
!   二选一。
!
! Fortran:   通过（gfortran i4 / i8 / r8 编译 + 运行 exit 0，stdout 有 PASS 自检）
! alforce:   失败（CPP_BUILD_FAIL: 'traverse_callback_' was not declared in this
!                   scope; did you mean '_p_traverse_callback'?
!                   'count_cb_' was not declared in this scope; did you mean 'count_cb'?）

module gap_cpdfu_mod
  implicit none

  abstract interface
     subroutine trav_iface(p, finished)
       implicit none
       integer, intent(in) :: p
       logical, intent(out) :: finished
     end subroutine trav_iface
  end interface

contains

  ! 对应 json_traverse：过程哑元 traverse_callback + CONTAINS 内的 walk。
  subroutine do_traverse(p, traverse_callback)
    integer, intent(in) :: p
    procedure(trav_iface) :: traverse_callback
    logical :: finished

    finished = .false.
    call walk(p)
    if (.not. finished) print '(A)', 'FAIL: callback never ran'

  contains

    ! 引用宿主哑元 traverse_callback（json_traverse 的 traverse 的形态）。
    subroutine walk(x)
      integer, intent(in) :: x
      call traverse_callback(x, finished)
    end subroutine walk

  end subroutine do_traverse

end module gap_cpdfu_mod

program gap_cpdfu_prog
  use gap_cpdfu_mod
  implicit none

  ! contained 过程名当实参传给带过程哑元的过程
  ! （is_child_of_callback / duplicate_key_func 的形态）。
  call do_traverse(7, count_cb)

contains

  subroutine count_cb(p, finished)
    implicit none
    integer, intent(in) :: p
    logical, intent(out) :: finished
    if (p == 7) then
       print '(A)', 'PASS: procedure dummy reached through a contained subprocedure'
    else
       print '(A,I0)', 'FAIL: ', p
    end if
    finished = .true.
  end subroutine count_cb

end program gap_cpdfu_prog
