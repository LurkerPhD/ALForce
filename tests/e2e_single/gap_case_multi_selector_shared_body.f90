! gap_case_multi_selector_shared_body.f90
!
! 症状 (BUILD_FAIL, 016-json-fortran 整批全 C++ 的 sweep, build_jsonfortran
! baseline, round 3, HEAD 9c21e4e7):
!
!   src/json_value_module.cpp 里 12 条错误, 全部是"同一个临时量被引用但从未声明":
!
!     error: '_f2c_retbuf_ucs4_join_default_0' was not declared in this scope;
!            did you mean '_f2c_retbuf_ucs4_join_default_6'?
!     error: '_f2c_retbuf_ucs4_join_default_1' ... _2 ... _3 ... _4   (共 10 条)
!     error: '_do_end_1' was not declared in this scope; did you mean '_do_end_2'?  (共 2 条)
!
!   这些引用全部落在 json_get_by_path_default 的 `select case (c)` 里 ——
!   具体是 `case (start_array, start_array_alt)` 与 `case (end_array,
!   end_array_alt)` 两块。同文件其它函数里**同样形态**的
!   `_f2c_retbuf_ucs4_join_default_N` 都声明得好好的 (例如落在 `_5`/`_6`/`_7`)。
!   两种临时量 (`_f2c_retbuf_*` 隐藏 CHARACTER 结果缓冲、`_do_end_<n>` 运行期
!   循环上界) 是**同一个**根因的两个落点 —— 名字一为转译器自造、一为循环自造,
!   与本机制无关。
!
! 归因实验(实测, 不是推断):
!   1. 把生产源里 `case (start_array,start_array_alt)` 改成单值
!      `case (start_array)` (只改这一处选择符个数), 重新转换整语料后
!      **10 条错误全部消失** —— 失败与选择符个数一一对应。
!   2. 同一最小探针, 只把 `case (v1, v2)` 换成 `case (v1)`:
!        多选择符 → 生成 `F2C_ABI_MODULE(u,j)(_f2c_retbuf_j_0.data(), ...)`
!                   但其声明 `f2c::fstring_dyn _f2c_retbuf_j_0 = f2c::retbuf(...)`
!                   **不存在** (编不过)
!        单选择符 → 声明 + 调用成对出现 (编得过)
!   3. 把 `dedup_cpp_var_decls` 换成恒等函数 (只这一处) 后, **声明回来了**,
!      生成的 C++ 直接编过。⇒ 删声明的就是它。
!
! 根因(语义权威 = CppIR 必须是**树**, 每个语句节点只有一个属主):
!   `src/lowering/stmt_hir.py::_lower_hir_select_case` 对一个 Fortran CASE 的
!   **每个选择符**都 append 一个 `CppCase`:
!
!       body_stmts = _lower_body(case.body, ...)      # 该 CASE 体, 只降级一次
!       body_stmts.append(CppBreak())
!       for sel in case.selectors:
!           cpp_cases.append(CppCase(value=val, body=list(body_stmts)))
!
!   `list(body_stmts)` 只复制了**外层列表**, 元素对象是**同一批** —— `case (v1, v2)`
!   的两个 CppCase 各持一份列表, 但列表里是**同一个** CppIf(及其同一个
!   `then_body` 列表)。而 `src/cpp_ir/transform.py::dedup_cpp_var_decls` 用一个
!   `seen` 集合**按树**遍历并**就地改写**: 走完 case 0 时该 CppIf 的 `then_body`
!   已把声明记入 `seen`, 再走 case 1 时命中的是**同一个** `then_body` 列表 ⇒
!   声明被判为重复而删掉 —— 两个 case 一起失去它。
!
!   插桩证实(CppIR 里 `CppCase.body` 各为独立 list, 但 `case[0].body[0] is
!   case[1].body[0]` 为真 —— 共享的是那个 CppIf 节点及其 `then_body`):
!
!       !! shared stmt object CppIf between case 0 and 1
!       !! shared stmt object CppBreak between case 0 and 1
!
!   触发条件是"多选择符 CASE 的体内 materialize 出一个临时量声明"。本案例带
!   **两种**落点, 兜住不同方向的代理修复:
!     - `case (1,2)` / `case (3,4)`: 体内一次 CHARACTER*(*) 函数调用 —— 生产里
!       那两个错误来自 **混合 KIND 的拼接运算符** `'CK 串'//'CDK 串'`, 它降级成
!       模块过程 `ucs4_join_default`(`character(len=(len(a)+len(b)))`, 假定长度
!       结果), 调用点因此补出隐藏结果缓冲区声明 `_f2c_retbuf_<fn>_<n>`;
!     - `case (5,6)`: 体内一个运行期上界的 DO 循环, 顶层带 `_do_end_<n>` 声明。
!       这条名字**不是** `_f2c_retbuf_*` —— "把 retbuf 名字从 dedup 里豁免掉"
!       的代理修复在这里照样 `not declared`。
!
! 判别轴 = **一个 Fortran CASE 带多个选择符, 且其体内产生临时量声明**。三条对照:
!   - 单选择符 (`case (1)`) 同体同调用 → 编译通过;
!   - 多选择符 (`case (1, 2)`) → 声明消失, `not declared`;
!   - 多选择符但体内无临时量 → 无声明可删, 编译通过 (本案例的 case (9, 8))。
!
! 选择符特意用**整数**字面量: 这样 `switch` 本身完全合法, 缺声明是唯一错误,
! 不与"CHARACTER 选择器发出 switch" `character_select_is_not_a_switch` 混淆。
!
! 注意区分(不是同一族):
!   - `gap_select_case_temp_crosses_label` 钉的是"声明在 case 标签之后导致跳转
!     跨过初始化" (declaration crossed by jump), 声明**在**;
!   - `gap_parameter_case_selector_not_constexpr` 钉的是选择符本身不是常量
!     表达式, 也与声明有无无关;
!   - 这里 switch 完全正常, 缺的是体内那个声明。
!
! 生产周期: sweep round 3 (build_jsonfortran baseline, 59 stem 全 C++ 混合构建)
!   失败: BUILD_FAIL — 5 TU FAILED 中本根因占 json_value_module.cpp 的 12 条
!
! 自检: bad 必须为 0, 且打印 'PASS'。

module gap_msc_util
  implicit none
  private
  public :: j
contains

  pure function j(a, b) result(r)
    !! CHARACTER*(*) 结果: 调用点必须 materialize 一个隐藏结果缓冲区
    character(len=*), intent(in) :: a, b
    character(len=len(a)+len(b)) :: r
    r = a // b
  end function j

end module gap_msc_util


module gap_msc_mod
  use gap_msc_util, only: j
  implicit none
  private
  public :: t, classify

  type :: t
    integer           :: nerr = 0
    character(len=40) :: last = ''
  contains
    procedure :: record
  end type t

contains

  subroutine record(me, msg)
    class(t), intent(inout) :: me
    character(len=*), intent(in) :: msg
    me%nerr = me%nerr + 1
    me%last = msg
  end subroutine record

  subroutine classify(me, k, n)
    !! 一个 CASE 带**两个**选择符: 两个 CppCase 共享同一句话体
    class(t), intent(inout) :: me
    integer, intent(in) :: k
    integer, intent(in) :: n
    integer :: m, s

    select case (k)
    case (1, 2)
      ! 体内有一次 CHARACTER*(*) 函数调用 ⇒ materialize 出隐藏结果缓冲区声明,
      ! 该声明被两个共享句体的 case 一起弄丢
      call me%record(j('Error in parse:', ' bad'))
    case (3, 4)
      call me%record(j('Error in classify:', ' other'))
    case (5, 6)
      ! 体内有一个**运行期上界**的 DO 循环 ⇒ 循环上界临时量 `_do_end_<n>`
      ! 声明在该 case 体顶层, 同样被弄丢。这条是关键: 它**不是**
      ! `_f2c_retbuf_*` 名字, 所以"把 retbuf 名字从 dedup 豁免掉"这类
      ! 代理修复在这里会留下同样的 `not declared`。
      s = 0
      do m = 1, n
        s = s + m
      end do
      me%last = 'do-sum'
      me%nerr = s
    case (9, 8)
      ! 对照: 这个多选择符分支体内没有临时量, 不会缺声明
      me%last = 'no-temp'
    case default
      me%last = 'default'
    end select
  end subroutine classify

end module gap_msc_mod


program gap_case_multi_selector_shared_body
  use gap_msc_mod, only: t, classify
  implicit none

  type(t) :: o
  integer :: bad

  bad = 0

  call classify(o, 1, 0)
  print '(A,I0,A,A,A)', 'k=1: nerr=', o%nerr, ' last=[', trim(o%last), ']'
  if (o%nerr /= 1) bad = bad + 1
  if (trim(o%last) /= 'Error in parse: bad') bad = bad + 1

  o%nerr = 0; o%last = ''
  call classify(o, 2, 0)
  print '(A,I0,A,A,A)', 'k=2: nerr=', o%nerr, ' last=[', trim(o%last), ']'
  if (o%nerr /= 1) bad = bad + 1
  if (trim(o%last) /= 'Error in parse: bad') bad = bad + 1

  o%nerr = 0; o%last = ''
  call classify(o, 3, 0)
  print '(A,I0,A,A,A)', 'k=3: nerr=', o%nerr, ' last=[', trim(o%last), ']'
  if (o%nerr /= 1) bad = bad + 1
  if (trim(o%last) /= 'Error in classify: other') bad = bad + 1

  o%nerr = 0; o%last = ''
  call classify(o, 5, 4)
  print '(A,I0,A,A,A)', 'k=5: nerr=', o%nerr, ' last=[', trim(o%last), ']'
  if (o%nerr /= 10) bad = bad + 1
  if (trim(o%last) /= 'do-sum') bad = bad + 1

  o%nerr = 0; o%last = ''
  call classify(o, 6, 3)
  print '(A,I0,A,A,A)', 'k=6: nerr=', o%nerr, ' last=[', trim(o%last), ']'
  if (o%nerr /= 6) bad = bad + 1
  if (trim(o%last) /= 'do-sum') bad = bad + 1

  o%nerr = 0; o%last = ''
  call classify(o, 9, 0)
  print '(A,A,A)', 'k=9: last=[', trim(o%last), ']'
  if (trim(o%last) /= 'no-temp') bad = bad + 1

  o%nerr = 0; o%last = ''
  call classify(o, 7, 0)
  print '(A,A,A)', 'k=7: last=[', trim(o%last), ']'
  if (trim(o%last) /= 'default') bad = bad + 1

  print '(A,I0)', 'bad=', bad
  if (bad == 0) print '(A)', 'PASS'

end program gap_case_multi_selector_shared_body
