! gap_local_parameter_expr_initializer_decl_dropped.f90
!
! 症状(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   一个**局部** PARAMETER 常量的声明被整条丢掉, 而它的引用仍在生成代码里,
!   于是名字未声明:
!
!     void __jf_test_12_mod_MOD_test_12(void*) {
!         ...
!         check_errors(f2c_arg(f2c_l4(f2c::abs(array_element - 1.0) <= tol)));
!                                                                   ^^^ 从未声明
!     }
!     error: 'tol' was not declared in this scope; did you mean 'atol'?
!
!   注意: 声明不是"发出后值错", 是**整条不存在** —— 生成的 .cpp/.h 里
!   既没有 `static f2c_r8 tol = ...;` 也没有把引用折成字面量。
!
! 来源: benchmark/016-json-fortran/json-fortran/test/jf_test_12.F90
!   module jf_test_12_mod → subroutine test_12(error_cnt):
!     real(wp), parameter :: TOL = 100*epsilon(1.0_wp)
!   test_12 体内直接使用:
!     call check_errors(abs(array_element - 1.0_wp) <= TOL)          (:96)
!     call check_errors(all(abs(fetched_array - reshape(...)) <= TOL)) (:144/147/151)
!   baseline(build_jsonfortran/f2c_log/baseline.log, round 10)里
!   test/jf_test_12.cpp 的**唯一**一条 error 就是它(:150), 同形 5 处。
!
! 根因(语义权威): 局部 PARAMETER 的**初始化式**。判别轴 = 初始化式是
!   "**含有内建函数调用的算式**"(不是在声明处被折成字面量的纯字面量算式,
!   也不是裸的内建调用)。实测对照(alforce, 同一形态只换初始化式):
!
!     real(8), parameter :: TOL = 1.0d-8            → static f2c_r8 tol = 1.0e-8;   OK
!     real(8), parameter :: TOL = epsilon(1.0d0)    → static f2c_r8 tol = f2c::epsilon(1.0e0);  OK
!     real(8), parameter :: TOL = 2.0d0*5.0d0       → static f2c_r8 tol = 10.0;     OK
!     integer,parameter  :: N   = 100*3             → static f2c_i4 n = 300;        OK
!     real(8), parameter :: TOL = 100*epsilon(1.0d0)→ **声明被丢掉**, 引用裸留  FAIL
!     real(8), parameter :: TOL = 2*epsilon(1.0d0)  → **声明被丢掉**             FAIL
!     real(8), parameter :: TOL = 100*sqrt(2.0d0)   → **声明被丢掉**             FAIL
!     real(8), parameter :: TOL = 100.0d0*epsilon(1.0d0) → **声明被丢掉**        FAIL
!
!   即: 声明与引用两侧不一致 —— 一侧认定"这是编译期常量, 不必声明",
!   另一侧却没有把引用折成值。哪一侧错由修复者定(AGENTS.md §5), 本案例只把
!   这个不一致钉死。
!
!   注意区分(不要误当成同一族): `gap_local_parameter_value_in_symbol_table`
!   (tests/codegen_check/)钉的是"局部 PARAMETER 的**值**必须进符号表, 否则
!   kind selector 折不掉", 其形态是 `integer,parameter :: wp = real32`;
!   本案例的轴是"初始化式含内建调用的**算式**时, **声明**整个消失"。
!
! 生产周期: sweep round 10(build_jsonfortran baseline, 59 stem 全 C++ 混合
!   构建, HEAD edb84ba6)
!   失败: BUILD_FAIL — 6 TU FAILED / 133 error
!     test/jf_test_12.cpp:150(本案例)
!
! 自检: error_cnt 必须为 0, 且打印 'PASS'、退出码 0。

module gap_lpexpr_mod
  implicit none
  private
  public :: check_tol

contains

  subroutine check_tol(x, error_cnt)
    !! TOL 是本子程序的局部 PARAMETER, 初始化式是"内建调用参与的算式"
    implicit none

    real(8), intent(in)  :: x
    integer, intent(out) :: error_cnt

    real(8), parameter :: TOL = 100*epsilon(1.0d0)

    error_cnt = 0

    if (abs(x - 1.0d0) <= TOL) then
      print '(A)', 'PASS'
    else
      print '(A)', 'FAIL'
      error_cnt = error_cnt + 1
    end if

    print '(A,ES12.5)', 'TOL=', TOL

  end subroutine check_tol

end module gap_lpexpr_mod


program gap_local_parameter_expr_initializer_decl_dropped
  use gap_lpexpr_mod, only: check_tol
  implicit none

  integer :: error_cnt

  call check_tol(1.0d0, error_cnt)
  print '(A,I0)', 'error_cnt=', error_cnt

end program gap_local_parameter_expr_initializer_decl_dropped
