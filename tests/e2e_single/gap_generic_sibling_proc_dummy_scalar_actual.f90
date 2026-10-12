! gap_generic_sibling_proc_dummy_scalar_actual.f90
!   来源: benchmark/016-json-fortran/json-fortran/
!         src/json_value_module.F90  (generic,public :: get => ... ,
!                                     MAYBEWRAP(json_get_array))
!                                     json_get_array's `procedure(json_array_callback_func) :: array_callback`
!         src/json_file_module.F90   (generic,public :: get => ... , json_get_array_by_path)
!         test/jf_test_05.F90        (call json%get('Correl.ID2', vv, found))
!
! 生产周期: sweep round 5 (build_jsonfortran baseline, 混合构建)  失败: BUILD_FAIL
!   11 个 TU FAILED / 201 条 error; 最大一族 = 45 条
!   ``'X_' was not declared in this scope; did you mean 'X'?``:
!     test/jf_test_03.cpp:  'ival_' / 'rval_'
!     test/jf_test_05.cpp:  'vv_' / 'found_' / 'd_'
!     test/jf_test_12.cpp:  'array_element_' / 'array_length_' / 'get_3d_from_array_'
!     test/jf_test_15.cpp:  'i_' / 'd_' / 'tf_'
!     test/jf_test_18.cpp:  'ival_'
!
! 归因: 【回归】, 不是潜伏缺陷解除遮蔽 —— 由 28835f63
!   (fix: gap_generic_dispatch_nonvalue_actual) 引入。
!   那一轮 (round 4, 08:55) 之前同一批 stem 的编译没出现过这一族; 本轮
!   (round 5, 11:39) reconvert 用当前 src/ 全量重建后出现。
!
! 根因: 泛型 type-bound 引用的【合并哑元表】被当作「本次调用绑定的哑元」。
!   src/passes/call_abi_classifier.py 的 `_classify_call_args` 用
!   `call_actual_dummies(node, ...)` 取得 dummies; 当具体过程无法解析时它
!   返回 generic 全部具体过程的哑元【并集】。随后 `_classify_arg` 里:
!
!       _code_address_dummy = any(dummy_is_procedure(d) for d in (dummies or []))
!       if _code_address_dummy:  return "external_func"
!
!   ⇒ 只要【任意一个别的具体过程】有 procedure 哑元 (这里 get_array 的
!      `array_callback`), 本次调用的【每一个】普通标量实参都被判成
!      external_func。而 external_func 的包装是「取过程地址」
!      (src/abi/call_lowering.py::_wrap_external_func):
!
!          CppReinterpretCast("void*", CppAddrOf(CppVariableRef(sym)))
!
!      sym 由 ABI 的 procedure 拼写给出 (emit_abi_func_name) —— 于是
!      生成 `reinterpret_cast<void*>(&vv_)`: 一个【任何模块都不定义】的
!      过程符号, 而该实参自己在本单元里被声明成了 `f2c_i4 vv`.
!
!   实测 (只读插桩, 未改 src/):
!     vv    -> external_func | in_unit_names=False is_ext=False cur=True
!                               curtype=f2c_i4 curparams=False
!     found -> external_func | in_unit_names=False is_ext=False cur=True
!                               curtype=f2c_l4 curparams=False
!     同一次运行里, 同一个名字在别的单元 (如 json_file_variable_info) 与
!     同一个哑元 (FOUND, f2c_l4) 配对时正确地拿到 "scalar" —— 证明偏差
!     来自【本次调用的哑元表】, 不是名字或类型。
!
! 语义权威: F2018 15.5.2.4 —— 实参与哑元【逐个】关联, 并集里别的具体过程
!   的 procedure 哑元与本实参无关; 且本单元自己的声明
!   (symbol table 的 cur_sym: `f2c_i4 vv`) 就是「它是标量」的权威答案。
!   判别轴 = 该实参绑定的那个哑元是不是 procedure, 不是「集合里有任何一个」。
!
! 边界 (判别对照, 已实测):
!   (a) 把 get_array 从 generic 里去掉 (只留 get_scalar)
!       -> 同一文件转换成功, 生成 `F2C_ABI_MODULE(..., get_scalar)(&g, &vv, &found)`。
!   (b) 把 type-bound 绑定换成【普通泛型接口】
!       (`interface pick; module procedure pick_scalar, pick_array; end interface`
!         且 pick_array 同样带 procedure 哑元)
!       -> 【不触发】, 生成正确的 `pick_scalar(&vv, &found)`。
!   ⇒ 判别轴是「type-bound generic 绑定」的合并哑元表, 不是「泛型」本身。
!     修复必须落在 type-bound 绑定这条路径, 且不得回退 (b)。
!
! Fortran:   通过 (gfortran i4 / i8 / r8 均 exit 0, stdout 有 PASS 自检,
!                 无 stderr; ifort 本机缺失, harness 侧照常判 FAIL)
! alforce:   失败 (CPP_BUILD_FAIL: 'vv_' was not declared in this scope;
!                   did you mean 'vv'?)

module gap_gspd_mod
  implicit none

  abstract interface
     subroutine cb_iface(element, i, count)
       implicit none
       integer, intent(in) :: element
       integer, intent(in) :: i
       integer, intent(in) :: count
     end subroutine cb_iface
  end interface

  type :: getter_t
     integer :: stored = 0
   contains
     procedure :: get_scalar
     procedure :: get_array
     generic :: get => get_scalar, get_array
  end type getter_t

contains

  subroutine get_scalar(self, val, found)
    class(getter_t), intent(inout) :: self
    integer, intent(out) :: val
    logical, intent(out), optional :: found
    val = 42
    if (present(found)) found = .true.
  end subroutine get_scalar

  ! The sibling specific whose procedure dummy is what makes the generic's
  ! merged dummy list contain a code address.
  subroutine get_array(self, cb)
    class(getter_t), intent(inout) :: self
    procedure(cb_iface) :: cb
    call cb(self%stored, 1, 1)
  end subroutine get_array

end module gap_gspd_mod

program gap_gspd_prog
  use gap_gspd_mod
  implicit none
  type(getter_t) :: g
  integer :: vv
  logical :: found

  found = .false.
  call g%get(vv, found)

  if (vv == 42 .and. found) then
     print '(A)', 'PASS: scalar actual through a generic with a procedure-dummy sibling'
  else
     print '(A,I0,L2)', 'FAIL: ', vv, found
  end if
end program gap_gspd_prog
