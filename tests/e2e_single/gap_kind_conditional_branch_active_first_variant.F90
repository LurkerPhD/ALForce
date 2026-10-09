! gap_kind_conditional_branch_active_first_variant.F90
!   判别变体 —— 与主案例 gap_kind_conditional_branch_generic_dispatch.F90
!   同一根因 (同一名字在条件编译的多个分支里各声明一次, 取哪一条必须由
!   **构建实际编译的那一支**决定), 换的是 **活动分支在源码里的位置**。
!
! 为什么要留这个变体: 最省事的代理修法是把"第一条声明胜出"改成"最后一条
! 声明胜出" —— 主案例里 gfortran/ifort 走的恰好是 **最后的** `#else` 支
! (`IK = int32`), 所以"last wins"在主案例上**当场通过**, 却仍然是错的:
! 换成 INT8 定义的构建, 参考编译器取的是**第一条**(`int8`, 1 字节)。
!
! 本变体的形状把这条判别轴钉死: 活动分支用 `#ifndef` 写在**源码最前面**,
! 被丢弃的分支反而在**最后**。
!
!     #ifndef GAP_KCB_UNUSED_MACRO      <- 未定义 -> 成立 (活动支, 第一条)
!       integer, parameter, public :: IK = int32
!     #else
!       integer, parameter, public :: IK = int8     <- 不编译 (最后一条)
!     #endif
!
! 实测 (只读探针, 未改 src/):
!   * 修复前 ("第一条胜出"): 取到 int32 -> 恰巧正确 -> 本变体**不红**;
!   * "最后一条胜出" 的代理修法: 取到 int8 (1 字节) -> 泛型 specific 的哑元
!     被定型 f2c_i1, 实参是 4 字节 -> 类型身份不等 -> 无 specific 命中 ->
!     `h%info` 留在 cpp_type=None -> H008 -> 整个单元产不出 .cpp;
!   * 本修复 (按构建实际编译的那一支): 取到 int32 -> PASS。
!   => 本变体单独钉住"分支的**位置**不是判据, 构建**编译了哪一支**才是"。
!   (主案例的 `#else` 在最后, 本变体的活动支在最前 —— 任何按源码顺序取舍的
!   修法必然在其中之一上失败。)
!
! Fortran:   通过 (4 个配置均 exit 0, stdout 有 PASS 自检, stderr 为空)

module gap_kcb_af_mod
  use, intrinsic :: iso_fortran_env, only: int8, int32
  implicit none

  ! 活动支在前, 被丢弃的支在后 —— 与主案例正好相反。
#ifndef GAP_KCB_UNUSED_MACRO
  integer, parameter, public :: IK = int32
#else
  integer, parameter, public :: IK = int8
#endif

  type, public :: holder
  contains
    procedure, public :: info_i => holder_info
    generic,   public :: info => info_i
  end type holder

contains

  subroutine holder_info(me, var_type)
    class(holder), intent(inout) :: me
    integer(IK), intent(out) :: var_type
    var_type = 7
  end subroutine holder_info

end module gap_kcb_af_mod

program gap_kind_conditional_branch_active_first_variant
  use gap_kcb_af_mod
  use, intrinsic :: iso_fortran_env, only: int32
  implicit none

  type(holder) :: h
  integer(int32) :: vt

  vt = 0
  call h%info(var_type=vt)
  print '(A,I0)', 'vt=', vt
  if (vt == 7) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if

end program gap_kind_conditional_branch_active_first_variant
