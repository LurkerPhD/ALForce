! gap_parameter_case_selector_not_constexpr.f90
!
! 症状(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran baseline, round 11):
!   `SELECT CASE` 的**分支选择符**是一个**程序单元作用域的 PARAMETER 常量**
!   时, 生成的 C++ 把该常量发成普通对象, 于是 case 标签不是常量表达式:
!
!     static f2c_i4 state_initial = 1;      // ← 可变 static, 不是 constexpr
!     ...
!     switch (current_state) {
!         case state_initial:               // error: not usable in a constant expression
!   error: the value of 'state_initial' is not usable in a constant expression
!   note:  'f2c_i4 state_initial' is not const
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   subroutine parse_value_nonrecursive(json, unit, str, value):
!     integer(IK),parameter :: STATE_INITIAL      = 1_IK     (:11365)  ← 在**过程体内**
!     ...
!     select case (current_state)                             (:11416)
!       case (STATE_INITIAL)                                  (:11421)
!   baseline 里 json_value_module.cpp 的 7 个 state_* 各报两遍, 共 14 条。
!
! 根因(语义权威): 分支选择符必须是**常量表达式**(F2018 11.1.3 / C++ [stmt.switch]),
!   而 PARAMETER 是"具名编译期常量"。生成端为了让 `&param` 保持 `void*` ABI
!   兼容, 把**过程单元作用域**的 PARAMETER 发成 `static <T> k = v;`(可变 static,
!   见 src/passes/lower_to_cppir.py 的 _build_unit_param_decls 注释: constexpr 的
!   `&k` 是 const void* 过不了 void*-ABI, 且实测在 MYSTRAN 上贵 3.25% CPU)。
!   两条约束因此正面冲突: 同一个名字既要能取址, 又要能在 case 标签里当常量。
!   修法由修复者定(AGENTS.md §5) —— 但**不得**把 PARAMETER 整体退回 constexpr
!   (那会退回性能回归), 该冲突只能在 case 标签这一侧解决。
!
!   判别轴 = **PARAMETER 常量的作用域是过程单元** (声明在过程体内), 且它出现在
!   case 选择符位置。实测对照(alforce, 只换声明位置):
!
!     module 作用域 integer,parameter :: K = 1  → constexpr f2c_i4 k = 1;  case k:  OK
!     过程单元作用域 integer,parameter :: K = 1 → static    f2c_i4 k = 1;  case k:  FAIL
!
!   (文件作用域的 module 常量走 is_constexpr_def 分支, 过程单元常量走 is_static
!   分支 —— 见 src/passes/lower_to_cppir.py 的 _build_file_param_globals /
!   _build_unit_param_decls。)
!
!   同一个常量作普通值读取(赋值/比较/输出)是**合法**且必须继续工作 —— 本案例
!   两种用法都带, 让"把 PARAMETER 一律发成 constexpr"这类一刀切修法付出代价。
!
!   注意区分(不是同一族): `gap_select_case_temp_crosses_label` 钉的是"在 case
!   标签之后声明局部变量导致跳转跨过初始化"; 本案例的标签本身就不是常量。
!
! 生产周期: sweep round 11(build_jsonfortran baseline, 59 stem 全 C++ 混合
!   构建, HEAD ffd2089f)
!   失败: BUILD_FAIL — 4 TU FAILED / 123 error
!     src/json_value_module.cpp(本案例, 14 条)
!
! 自检: error_cnt 必须为 0, 且打印 'PASS'。

module gap_case_selector_mod
  implicit none
  private
  public :: classify, state_code

contains

  subroutine classify(current_state, code)
    !! 分支选择符是本**过程单元**作用域的 PARAMETER
    implicit none

    integer, intent(in)  :: current_state
    integer, intent(out) :: code

    ! Parser states —— 声明在过程体内, 因此是单元作用域
    integer, parameter :: STATE_INITIAL      = 1
    integer, parameter :: STATE_OBJECT_START = 2
    integer, parameter :: STATE_DONE         = 3

    code = 0

    select case (current_state)

    case (STATE_INITIAL)
      code = 10
    case (STATE_OBJECT_START)
      code = 20
    case (STATE_DONE)
      code = 30
    case default
      code = -1

    end select

  end subroutine classify

  integer function state_code(n)
    !! 同一个常量作普通值读取 —— 这一侧必须继续工作
    implicit none
    integer, intent(in) :: n

    integer, parameter :: STATE_INITIAL      = 1
    integer, parameter :: STATE_OBJECT_START = 2
    integer, parameter :: STATE_DONE         = 3

    if (n == STATE_INITIAL) then
      state_code = STATE_INITIAL
    else if (n == STATE_OBJECT_START) then
      state_code = STATE_OBJECT_START
    else
      state_code = STATE_DONE
    end if

  end function state_code

end module gap_case_selector_mod


program gap_parameter_case_selector_not_constexpr
  use gap_case_selector_mod, only: classify, state_code
  implicit none

  integer :: error_cnt, code

  error_cnt = 0

  call classify(1, code)
  print '(A,I0)', 'classify(1)=', code
  if (code /= 10) then
    print '(A)', 'FAIL: classify(1)'
    error_cnt = error_cnt + 1
  end if

  call classify(2, code)
  print '(A,I0)', 'classify(2)=', code
  if (code /= 20) then
    print '(A)', 'FAIL: classify(2)'
    error_cnt = error_cnt + 1
  end if

  call classify(3, code)
  print '(A,I0)', 'classify(3)=', code
  if (code /= 30) then
    print '(A)', 'FAIL: classify(3)'
    error_cnt = error_cnt + 1
  end if

  call classify(9, code)
  print '(A,I0)', 'classify(9)=', code
  if (code /= -1) then
    print '(A)', 'FAIL: classify(9)'
    error_cnt = error_cnt + 1
  end if

  print '(A,I0)', 'state_code(2)=', state_code(2)
  if (state_code(2) /= 2) then
    print '(A)', 'FAIL: state_code(2)'
    error_cnt = error_cnt + 1
  end if

  print '(A,I0)', 'error_cnt=', error_cnt
  if (error_cnt == 0) print '(A)', 'PASS'

end program gap_parameter_case_selector_not_constexpr
