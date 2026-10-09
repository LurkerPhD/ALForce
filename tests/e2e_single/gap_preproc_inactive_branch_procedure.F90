! gap_preproc_inactive_branch_procedure.F90
!   来源: benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!         (json_file_get_real64 / wrap_json_file_get_real64 /
!          json_file_get_real64_vec / wrap_json_file_get_real64_vec /
!          json_file_add_real64* / json_file_update_real64* —— 全部位于
!          `#ifdef REAL128` 块内)
!         src/json_value_module.F90  (json_get_real64* —— 同一 REAL128 块;
!                                     另有 resize_stack 的 HirBinaryOp)
!         src/json_string_utilities.F90 (to_uni_vec —— 同一 REAL128 块)
!
! 生产周期: 016-json-fortran 全量 reconvert, stem test/jf_test_46.F90
! 失败: F2C_FAIL -> HIR gate (H007 + H008)
!
! 根因: 预处理器的一个 **非活动** 分支 (#ifdef <未定义宏> / #if 0) 里的过程,
!       alforce 仍然把它转换出来, 但该过程的过程体局部声明没有进入编译单元
!       的作用域符号表。于是过程内对局部名的每一次引用都查不到符号:
!
!           error[H007]: unit 'JSON_FILE_GET_REAL64' references variable
!                        'tmp' which resolves to no symbol in the scoped
!                        symbol table
!           error[H008]: unit 'JSON_FILE_GET_REAL64' contains an untyped
!                        expression (HirVariable): ExprTypeResolutionPass
!                        left cpp_type=None
!
!       HIR gate 判定该单元完整性失败 -> 不产出 .cpp -> 整个文件 F2C_FAIL。
!       016 里因此一次性丢掉 json_file_module.F90 与 json_value_module.F90
!       两个 MODULE, 它们的 Fortran consumer (jf_test_02 / jf_test_11) 随之
!       拿不到模块类型, 也一起 F2C_FAIL。
!
! 判别轴: 分支必须 **非活动**。`#if 1`(活动) 或宏已定义时同一过程转换正常;
!       `#if 0` 与 `#ifdef <未定义宏>` 都复现。
!
! Fortran:   通过 (编译并运行, 输出 "gap_preproc_inactive_branch_procedure: ok")
! alforce:   失败 (error[H007] + error[H008], 不产出 .cpp)
!
! 期望修复方向 (仅作参考, 由 alforce-tdd 定夺): 非活动分支里的过程不应被
!       转换 (与 #if 0 的语义一致), 或者其局部声明必须像活动分支一样进入
!       作用域符号表 —— 二者取其一, 都不能靠放宽 H008 来消除症状。
program gap_preproc_inactive_branch_procedure
  implicit none

  integer :: n

  n = 0
  call run_test(n)
  if (n /= 1) then
     write(*, '(A)') 'gap_preproc_inactive_branch_procedure: FAILED'
     stop 1
  end if

contains

  ! 非活动分支 (#ifdef REAL128 且 REAL128 未定义): 该过程不会被编译,
  ! 但 alforce 会转换它, 并丢失其局部声明 -> H007/H008。
#ifdef REAL128
  subroutine real128_only()
    use, intrinsic :: iso_fortran_env, only: real64
    real(real64) :: tmp
    tmp = 2.0_real64
    write(*, '(A,F0.1)') 'real128_only: ', tmp
  end subroutine real128_only
#endif

  subroutine run_test(nn)
    integer, intent(out) :: nn
    nn = 1
    write(*, '(A)') 'gap_preproc_inactive_branch_procedure: ok'
  end subroutine run_test

end program gap_preproc_inactive_branch_procedure
