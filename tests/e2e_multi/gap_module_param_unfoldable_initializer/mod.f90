! gap_module_param_unfoldable_initializer — mod.f90
!
! 症状(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran baseline, round 12):
!   一个 **模块作用域** 的具名常量, 其初始化式**折不出字面量**时, 生成端发出
!   一条**初始化式被丢空**的对象定义, 而**不导出**该名字:
!
!     // mod.cpp : 定义存在, 值是空的
!     f2c_i4 F2C_ABI_MODULE(unfoldable_params, real_exponent_digits) = {};
!     f2c_i4 F2C_ABI_MODULE(unfoldable_params, max_numeric_str_len)  = {};
!
!     // mod.h   : 只有 runtime 头, 两个名字都没有 extern 声明
!
!   于是 USE 该模块的**消费方**只能把这个名字当裸标识符发出来:
!
!     error: 'real_exponent_digits' was not declared in this scope
!     error: 'max_numeric_str_len'  was not declared in this scope
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_parameters.F90
!     integer(IK),parameter :: real_precision = rp_safety_factor*precision(1.0_RK) + rp_addl_safety
!     integer(IK),parameter :: maxexp = maxexponent(1.0_RK)
!     integer(IK),parameter :: minexp = minexponent(1.0_RK)
!     integer(IK),parameter :: real_exponent_digits = floor( 1_IK + log10( real(max(maxexp,abs(maxexp)), kind=RK) ) )
!     integer(IK),parameter :: max_numeric_str_len = real_precision + real_exponent_digits + 6_IK
!   消费方 json_value_module.F90 / json_string_utilities.F90(`use json_parameters`)
!   在表达式位置引用它们 ⇒ baseline.log 里
!   json_value_module.cpp 的 `max_numeric_str_len` 5 条 +
!   `real_exponent_digits` 1 条(另见 `_f2c_len_path_safe` 一族同源)。
!
! 根因(语义权威): 模块常量在 C++ 里**没有链接符号可用** —— 一个具名常量
!   必须在消费点被**内联**。该内联值来自初始化式的常量折叠
!   (src/param_expr.py::resolve_hir_param_expr)。折叠返回 None 时, 模块常量的
!   发出侧**没有"渲染成未折叠表达式"的兜底**: 它照发一条对象定义, 但初始化式
!   写空(`= {}`), 且不进模块头。对照**过程单元作用域**的同一条式子: 单元常量
!   走的是"未折叠表达式直接当 static 初始化式"那条路, 一切正常 ——
!
!     ! 同一个过程体内的等价写法(alforce 实测, 全部正确):
!     static f2c_i4 lred = f2c::floor<f2c_i4>(1.0f + std::log10(f2c::real(f2c::max_int(128, f2c::abs(-125)))));
!     static f2c_i4 lmax = lred + 6;
!
!   判别轴 = **模块作用域** + **初始化式折叠失败**。两者缺一不可:
!     * 纯值算式(module 作用域 `1*precision(1.0)+2`)折叠成功 ⇒ `constexpr`, 正常;
!     * 折叠失败但**过程单元**作用域 ⇒ 未折叠表达式兜底成 static, 正常;
!     * 折叠失败 + 模块作用域 ⇒ 本案例。
!   `log10(real(...))` 是语料里真实存在的**首个**折不断的调用(实数超越函数不在
!   src/param_expr.py 的 _MODEL_BY_TYPE / _VALUE_OF_FIRST_ARG / _VALUE_OF_ALL_ARGS
!   任何一张表里); 而 `max_numeric_str_len` 自己的初始化式里**没有任何调用** ——
!   它折不断只是因为**操作数**折不断, 所以修法必须覆盖"链", 不能只覆盖
!   "顶层是调用"这一形状。
!
!   修法由修复者定(AGENTS.md §5)。注意 `= {}` 那条定义不只是编译错误(消费方),
!   它本身就是一个**静默错值**(0): 若只把名字导出、值仍空, 案例的输出自检会 FAIL。
!
! 生产周期: sweep round 12(build_jsonfortran baseline, 59 stem 全 C++ 混合
!   构建, HEAD 2f492f40)
!   失败: BUILD_FAIL — 4 TU FAILED / 107 error
!
! 自检: error_cnt 必须为 0, 且打印 'PASS'。
module unfoldable_params
  implicit none
  private
  public :: rp_safety_factor, rp_addl_safety, real_precision, &
            maxexp, minexp, real_exponent_digits, &
            max_numeric_str_len, max_integer_str_len

  ! ── 1) 全部由**值**折叠出来的一支(对照: 这一支本来就正确, 语料里
  !       real_precision 也确实是 constexpr 17) ──────────────────────
  integer, parameter :: rp_safety_factor = 1
  integer, parameter :: rp_addl_safety   = 2
  integer, parameter :: real_precision = rp_safety_factor*precision(1.0) + rp_addl_safety

  ! ── 2) 折不断的调用: log10 的实参是另一个查询的结果 ────────────────
  integer, parameter :: maxexp = maxexponent(1.0)
  integer, parameter :: minexp = minexponent(1.0)
  integer, parameter :: real_exponent_digits = floor(1.0 + log10( &
                            real(max(maxexp, abs(minexp)))))

  ! ── 3) **纯算式链**: 本式无任何调用, 折不断只因操作数折不断 ─────────
  integer, parameter :: max_numeric_str_len = real_precision + real_exponent_digits + 6

  ! ── 4) 对照: 纯字面量, 必须继续工作 ────────────────────────────────
  integer, parameter :: max_integer_str_len = 256

end module unfoldable_params
