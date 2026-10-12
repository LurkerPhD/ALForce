! gap_contained_proc_address_drops_capture.f90
!   一个 CONTAINS 内的子程序，其【地址】被当作实参交给 procedure(iface) 哑元
!   （即过程代码地址，F2018 15.5.2.4），而该子程序【又读写了宿主过程的局部变量】。
!   alforce 生成的 lambda 被清空捕获默认值（`[](void* _p_i){...}`），而函数体里
!   仍引用宿主局部 `acc`，g++ 报：
!       'X' is not captured
!       note: the lambda has no capture-default
!       note: 'f2c_i4 acc' declared here
!
! 来源: benchmark/016-json-fortran/json-fortran/
!   src/json_value_module.F90:1815  subroutine get_string_lengths(...)  ← CONTAINS 内
!   src/json_value_module.F90:1770  call json%get(p, array_callback=get_string_lengths)
!   该回调体引用宿主 json_string_info 的 locals：initialized / get_max_len /
!   get_ilen / ilen / max_str_len / found（F90 1786-1797 行附近）。
!   同族还有 json_value_module.F90:2953 is_child_of_callback（读宿主 p2）、
!   6040 duplicate_key_func（读宿主 has_duplicate）、
!   jf_test_12.F90 的 raw_array。
!
! 生产周期: sweep round 7（build_jsonfortran baseline，59 stem 全 C++ 混合构建）
!   失败: BUILD_FAIL — 6 TU FAILED / 191 error
!     json_value_module.cpp:627-675  'initialized' / 'get_ilen' / 'ilen' /
!                                    'get_max_len' / 'max_str_len' / 'found'
!                                    is not captured   （本案例复现的形态）
!     json_value_module.cpp:1384     'p2' is not captured
!     json_value_module.cpp:3797     'has_duplicate' is not captured
!     test/jf_test_12.cpp:85         'raw_array' is not captured
!
! 归因: 【不是】reconvert 回归，也【不是】跨编译器浮点噪声 —— 这是编译期
!   BUILD_FAIL，baseline 里没有任何 benchmark DIFF。（同族既有结论：
!   round 1-6 一脉相承的「潜伏缺陷被逐层解除遮蔽」，见 f2c_log/ + edd_loop.log。）
!
! 根因（实测）: `CallABIClassifierPass` 把「以 CONTAINS 子程序名作 procedure
!   哑元的实参」判为 `contained_proc`（src/passes/call_abi_classifier.py），
!   该判词在 lowering 里驱动两件事：
!     (a) 引用点发 `f2c::proc_address(<lambda>)`
!         （src/passes/lower_to_cppir.py `_collect_contained_address_names`
!          → `_lower_contains_lambdas` 的 `capture=""`）；
!     (b) 该 lambda 的**捕获默认值被清空**（由 `[&]` 变 `[]`），因为运行时
!         `f2c::proc_address` 用 `+fn`（函数指针转换）取出代码地址，而该转换
!         只对**不捕获**的闭包成立（src/runtime/abi_mangle.h）。
!   于是「能被 ABI 取地址」与「能按 Fortran 宿主关联访问宿主局部」在同一种
!   闭包上互斥：(b) 一旦清空捕获，函数体里对宿主局部的引用即编译不过。
!   Fortran 语义上这两件事必须同时成立 —— 本案例用 gfortran 实测：
!   内部过程作为实参传递时宿主变量仍然可见并正确累加（见下方自检输出）。
!
! 判别轴（对照，已实测）:
!   * 已有的 gap_contained_proc_dummy_forwarded_unresolved.f90 其内部过程
!     count_cb 只打印字面量、不读宿主局部 ⇒ 清空捕获无害，该案例 PASS。
!     本案例是它的**判别性变体**：同一分类路径 + 内部过程读宿主局部。
!   * 被【调用】（而非取地址）的内部过程走 `[&]`，正常物化
!     （既有的 gap_contains_host_local_* 一族）；本案例必须取地址。
!   * 旧版 src（0ec686a3^，`proc_address` 与 `capture` 均未引入）在同一案例上
!     报的是**另一个**错误：`'accumulate_' was not declared in this scope`
!     （过程名拼写悬空）。即本形态在修复前也编不过，只是在 (a) 修好之后
!     才把 (b) 露出来。
!
! 语义权威: 一个 CONTAINS 子程序作为过程实参交出时，它既是「可被 ABI 取代码
!   地址的实体」，又仍然遵守宿主关联（F2018 19.5.4）。生成代码必须让**同一个**
!   闭包同时满足这两点，而不是用「清空捕获」换取函数指针转换。
!
! Fortran:   通过（gfortran 编译 + 运行 exit 0，stdout 打印 PASS 自检）
! alforce:   失败（CPP_BUILD_FAIL: 'acc' is not captured /
!                   note: the lambda has no capture-default）

module gap_cpadc_mod
  implicit none

  abstract interface
     subroutine cb_iface(i)
       implicit none
       integer, intent(in) :: i
     end subroutine cb_iface
  end interface

contains

  ! 对应 json%get(p, array_callback=...)：过程哑元承载一个代码地址。
  subroutine apply(cb, n)
    procedure(cb_iface) :: cb
    integer, intent(in) :: n
    call cb(n)
  end subroutine apply

  ! 对应 json_string_info + 其 CONTAINS 的 get_string_lengths。
  subroutine outer(n, total)
    integer, intent(in) :: n
    integer, intent(out) :: total
    integer :: acc

    acc = 0
    call apply(accumulate, n)
    total = acc

  contains

    ! 内部过程的地址被交出（实参），同时读写了宿主局部 acc。
    subroutine accumulate(i)
      integer, intent(in) :: i
      acc = acc + i
    end subroutine accumulate

  end subroutine outer

end module gap_cpadc_mod

program gap_cpadc_prog
  use gap_cpadc_mod
  implicit none
  integer :: total

  call outer(7, total)
  if (total == 7) then
     print '(A)', 'PASS: contained procedure handed out as a code address still sees the host local'
  else
     print '(A,I0)', 'FAIL: total=', total
  end if
end program gap_cpadc_prog
