! gap_param_contains_dummy_extent — CONTAINS 内部过程的数组假参，其显式形状
! 界引用 USE ... ONLY 导入的 PARAMETER 常量；deepf2c 在假参 void* 重建路径
! 发出裸名引用（`std::array<int,1>{meldts-1}`），而非内联常量 →
! 'meldts' was not declared in this scope。
!
! 来源: benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90
!   SUBROUTINE LINK0
!     USE SCONTR, ONLY : ... MELDTS ...          (MELDTS = 16, SCONTR PARAMETER)
!     CONTAINS
!     SUBROUTINE ELDT_PROC_FOR_RESTART ( CHK_ELDT_BIT )
!       USE SCONTR, ONLY : ... MELDTS ...
!       INTEGER(LONG), INTENT(IN) :: CHK_ELDT_BIT(0:MELDTS-1)
! 生成的 LINK0.cpp（lambda 化内部过程）:
!   f2c::arr<f2c_i4, 1> chk_eldt_bit(static_cast<f2c_i4*>(_p_chk_eldt_bit),
!       std::array<int, 1>{meldts-1}, std::array<int, 1>{0});
!   → error: 'meldts' was not declared in this scope
!
! Root cause: 内部过程假参经 void* 传递后重建 typed arr view 时，shape 表达
! 式（meldts-1）未内联 PARAMETER、也未加 F2C_ABI_MODULE 前缀，发出裸名。
! 注意与 gap_module_param_array_extent（局部数组界）路径不同：这里是假参
! shape 重建路径，CONTAINS 内部过程是复现前提。
!
! Fortran:   PASS (prints PASS)
! deepf2c:   FAIL (build: 'meldts' was not declared in this scope)
module gap_param_ext_mod
  implicit none
  integer, parameter :: meldts = 16
end module gap_param_ext_mod
