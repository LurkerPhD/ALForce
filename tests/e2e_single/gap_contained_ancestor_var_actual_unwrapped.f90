! gap_contained_ancestor_var_actual_unwrapped.f90
!   被 CONTAINS 子程序引用的【宿主(contained 的祖先)变量】，作为 type-bound
!   generic 引用的实参写出时是【裸名】；生成代码里它的存储属于外层 unit，
!   内层子程序的名字解析够不到它 ⇒ 该实参不是「本单元声明的标量」，于是被
!   按【过程名】形态降级包装：
!       reinterpret_cast<void*>(&name_)      （emit_abi_func_name 拼出的过程拼写）
!   g++ 报：
!       'name_' was not declared in this scope; did you mean 'name'?
!
! 来源: benchmark/016-json-fortran/json-fortran/
!   test/jf_test_18.F90
!       program 说明部分声明 ival / found / ok / iresult（宿主变量）
!       文件末尾  contains  subroutine go(iresult)
!         line 88..91:  call json%get(p,'a.val', ival,found); ok(1) = ival==iresult(1)
!       ^^^ go 引用的是 PROGRAM 说明部分的 ival / found，不是自己的局部
!   src/json_value_module.F90:555
!       generic,public :: get => ... , MAYBEWRAP(json_get_array_by_path)
!       json_get_array 的哑元带 procedure(json_array_callback_func) （过程哑元）
!
! 生产周期: sweep round 6（build_jsonfortran baseline，59 stem 全 C++ 混合构建）
!   失败: BUILD_FAIL — 6 TU FAILED / 160 error
!     test/jf_test_18.cpp:38,43,48,53   'ival_'   ← 本案例复现的正是这 4 条
!     src/json_value_module.cpp:7161    'traverse_callback_'（同一名字解析机制，
!                                        见 gap_contained_proc_dummy_forwarded_unresolved）
!
! 归因: 【不是】reconvert 回归，也【不是】跨编译器浮点噪声 —— 这是编译期
!   BUILD_FAIL。baseline 里没有任何 benchmark DIFF（ninja 在编译阶段就停了）。
!
! 已实测的两个根因（都在转译器权威内；本案例针对第 1 个）：
!
!   (1) 宿主变量在 contained 子程序里【名字解析不到】。生成代码的形态是
!       `auto go = [&](...)` / 独立函数体，宿主 unit 的局部在【外层函数】里，
!       内层体既不捕获也不重新声明它。实测（`call g%get(eee)`，eee 声明在
!       PROGRAM 说明部分、只被 CONTAINS 内的 go 引用）：
!         生成  F2C_ABI_MODULE(mod, get_array)(&g, reinterpret_cast<void*>(&eee_));
!         编译  'eee_' was not declared in this scope; did you mean 'eee'?
!       把【测试程序的 6 行代码原样搬进 contained 子程序、只把 eee 的声明从
!       PROGRAM 说明部分移进 go】⇒ 立刻正确（`get_value(&g, &eee)`）。即判别轴
!       是「变量声明在 contained 的祖先 unit」，不是名字、不是类型、不是 generic。
!
!   (2) 「本单元声明了同名变量」这一形参对【祖先 unit 的宿主变量】不成立。
!       src/passes/call_abi_classifier.py 的 `_classify_call_args` 在 **contained
!       子程序体**里带 `current_name = "go"` 调用 `call_actual_dummies(node, ...)`；
!       src/hir/call_args.py 的 `bound_target(via, ...)` 需要「所在 UNIT 说了算」
!       （src/hir/bindings.py 的 CHILD-UNIT-OWNS-ITS-NAME 规则），而 via 上因
!       (1) 没有 `bound_target` ⇒ 回退到合并作用域表 ⇒ 解析成【别的 unit 的下标】
!       ⇒ 泛型派发选错具体过程。实测（只读插桩，未改 src/）：
!         DISP member=get actuals=['eee'] -> 'get_array'    ← 选错
!         SEL  specific=get_value params=['SELF','VAL'] accepts=False
!              （dummy VAL=f2c_i4  vs  actual=PROCEDURE，类型不同故落选）
!         SEL  specific=get_array params=['SELF','CB']  accepts=True
!              （CB 的 identity 也是 'PROCEDURE' ⇒ 与裸名实参同源同一答案）
!         DBG  name=eee unit=go codeaddr=True cur_sym=False in_params=False
!       '(1) 让实参名解析不到 → (2) 让 bound_target 回退到合并表解析成别的 unit
!        的下标'，于是派发把 procedure 身份的实参匹配给 procedure 哑元的兄弟
!        （`get_array`）。
!
!   (2) 是「解析不到时的回退」的后果，不是独立缺陷：同一个 shared
!   `bound_target` 缓存（src/hir/bindings.py）在**正常解析**时是工作良好的
!   （同一测试程序里 `call g%get(fff)`，fff 是 PROGRAM 的局部、调用在 unit
!   body 里 ⇒ 生成正确的 `get_value(&g, &fff)`）。所以本案例围绕 (1) 建，
!   (2) 作为它的可观测后果一并记录。
!
! 边界（对照，均已实测；修复不得破坏）:
!   * 同一调用写在 unit body 里（不在 CONTAINS 内）⇒ 正确
!     （`get_value(&g, &fff)`）。
!   * 引用宿主变量写在【自己的】CONTAINS 里但在被包含层的宿主 unit 内
!     （v3/v5：call 与声明同在 go 内）⇒ 正确（`get_value(&g, &ddd)`）。
!   * 只有 sibling 有 procedure 哑元这一条【单独】不触发：
!     `call g%get(fff)`（fff 在 PROGRAM body 内被引用）生成正确的
!     `get_value(&g, &fff)`。
!   * 结论: 触发条件是「变量声明在 contained 的祖先 unit」与「该实参写出时是
!     裸名、且本单元的哑元表里出现 procedure 哑元」两者同时成立。
!
! 语义权威: 名字的含义由「所在 UNIT 自己说了算」（宿主关联 F2018 19.5.4：
!   内层引用未在自身声明部分声明的名字，解析到宿主 unit 的局部实体）；
!   ABI/降级则问【该实参绑定的那个哑元】是不是 procedure（F2018 15.5.2.4）,
!   而不是「合并哑元表里有没有出现过 procedure」。
!
! Fortran:   通过（gfortran i4 / i8 / r8 编译 + 运行 exit 0，stdout 有 PASS 自检）
! alforce:   失败（CPP_BUILD_FAIL: 'eee_' was not declared in this scope;
!                   did you mean 'eee'?）

module gap_chava_mod
  implicit none

  abstract interface
     subroutine cb_iface(element, i, count)
       implicit none
       integer, intent(in) :: element, i, count
     end subroutine cb_iface
  end interface

  type :: getter_t
     integer :: stored = 11
   contains
     procedure :: get_value
     procedure :: get_array
     generic :: get => get_value, get_array
  end type getter_t

contains

  ! 具体过程 A：第 2 个哑元是【值】哑元。
  subroutine get_value(self, val)
    class(getter_t), intent(inout) :: self
    integer, intent(out) :: val
    val = self%stored
  end subroutine get_value

  ! 具体过程 B：第 2 个哑元是【过程】哑元。它使 generic 的合并哑元表里出现一个
  ! procedure 哑元 —— 这正是 jf_test_18 里 json_get_array 的角色。
  subroutine get_array(self, cb)
    class(getter_t), intent(inout) :: self
    procedure(cb_iface) :: cb
    call cb(self%stored, 1, 1)
  end subroutine get_array

end module gap_chava_mod

program gap_chava_prog
  use gap_chava_mod
  implicit none
  type(getter_t) :: g

  ! 宿主变量：声明在 PROGRAM 的说明部分，只被 CONTAINS 内的 go 引用。
  ! （对应 jf_test_18 里 PROGRAM 说明部分的 ival / found。）
  integer :: eee

  eee = 0
  call go()

  if (eee == 11) then
     print '(A)', 'PASS: host variable passed as an actual through a type-bound generic'
  else
     print '(A,I0)', 'FAIL: ', eee
  end if

contains

  ! 裸名 eee 在这里解析到【宿主 unit（PROGRAM）】的局部实体 —— 不是 go 自己的。
  subroutine go()
    call g%get(eee)
  end subroutine go

end program gap_chava_prog
