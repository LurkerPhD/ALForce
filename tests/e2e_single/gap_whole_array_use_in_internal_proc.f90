! gap_whole_array_use_in_internal_proc.f90
!
! 症状(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   一个**局部** LOGICAL 数组在**内部过程(internal procedure)**里被当
!   整数组使用(all(ok)), 但声明仍然发成了内联存储的 farrs:
!
!     f2c::array<f2c_l4, 1, f2c::ext<4, 1>, f2c::own> ok;   // 又名 farrs<f2c_l4,4,1>
!     ...
!     if (f2c::all(ok)) {                                   // arr-only 重载集
!
!   g++ 报(与 baseline 逐字相同):
!     error: no matching function for call to
!            'all(f2c::array<f2c_l4, 1, f2c::ext<4, 1>, f2c::own>&)'
!     note: 'f2c::array<...,f2c::own>' {aka 'f2c::farrs<f2c_l4, 4, 1>'}
!           is not derived from 'const f2c::arr<f2c_l4, N>'
!
! 来源: benchmark/016-json-fortran/json-fortran/test/jf_test_18.F90
!   module jf_test_18_mod  →  subroutine test_18(error_cnt)  →  contains go
!   test_18 里 `logical(LK),dimension(4) :: ok`, go 里 `if (all(ok))`.
!   baseline(build_jsonfortran/f2c_log/baseline.log, round 10)里
!   test/jf_test_18.cpp 的**唯一**一条 error 就是它(:61)。
!
! 根因(语义权威): 局部数组是否可用内联存储(farrs)由
!   src/hir/array_use.py 的 names_used_whole() 判定 —— 它只遍历
!   `[hu] + hu.contains`, 即**文件顶层单元 + 它的直接 contains**, 深度 1。
!   本案例里使用点 go 是 test_18 的 contains(相对顶层 module 深度 2),
!   于是这次整数组使用**看不见**, 数组被判为"从未整数组使用"而转成 farrs。
!   farrs 只有逐元素 operator()/花括号重载, 整数组内建(all/any/count/
!   abs/cshift/... 以及 I/O 重载集)全部只对 arr 声明 —— 这不是优化失败,
!   而是把声明改成了错误的类型。
!
!   判别轴 = 整数组使用发生在**被声明单元的 contains 里**(内部过程),
!   而不是声明单元自己的体内。
!   * 同一单元体内直接使用(p7 形态)不命中 —— 该体被遍历。
!   * 声明单元是文件顶层 PROCEDURE(program/subroutine)时不命中可见性
!     缺失 —— 顶层单元本身就在遍历面上。
!   * 只在**逐元素**使用(ok(1)=...)时数组本就该是 farrs —— 那是正常优化。
!
! 生产周期: sweep round 10(build_jsonfortran baseline, 59 stem 全 C++ 混合
!   构建, HEAD edb84ba6)
!   失败: BUILD_FAIL — 6 TU FAILED / 133 error
!     test/jf_test_18.cpp:61(本案例) 与同形 1 条
!
! 自检: error_cnt 必须为 0, 且打印 'PASS'、退出码 0。

module gap_wauip_mod
  implicit none
  private
  public :: check_all_true

contains

  subroutine check_all_true(error_cnt)
    !! ok 是本子程序的局部数组, 只在它的内部过程 go 里被整数组使用
    implicit none
    integer, intent(out) :: error_cnt

    logical, dimension(4) :: ok

    error_cnt = 0
    ok(1) = .true.
    ok(2) = .true.
    ok(3) = .true.
    ok(4) = .true.

    call go()

  contains

    subroutine go()
      if (all(ok)) then
        print '(A)', 'PASS'
      else
        print '(A)', 'FAIL'
        error_cnt = error_cnt + 1
      end if
    end subroutine go

  end subroutine check_all_true

end module gap_wauip_mod


program gap_whole_array_use_in_internal_proc
  use gap_wauip_mod, only: check_all_true
  implicit none

  integer :: error_cnt

  call check_all_true(error_cnt)
  print '(A,I0)', 'error_cnt=', error_cnt

end program gap_whole_array_use_in_internal_proc
