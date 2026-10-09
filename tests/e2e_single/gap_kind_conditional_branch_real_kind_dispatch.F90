! gap_kind_conditional_branch_real_kind_dispatch.F90
!   来源: benchmark/016-json-fortran
!     json-fortran/src/json_kinds.F90  (RK 由 #ifdef REAL32/#elif REAL64/
!                                       #elif REAL128/#else real64 链选出)
!     json-fortran/src/json_value_module.F90 (泛型 type-bound 绑定的具体过程
!                                       哑元声明为 real(RK))
!
! 判别变体 —— 与主案例 gap_kind_conditional_branch_generic_dispatch.F90
! 同一根因 (条件编译链里选出的 KIND 参数被折到【第一条分支】而非构建实际
! 编译的那一支), 换的是 **KIND 族**: 主案例的判别哑元是 integer(IK), 本变体
! 是 real(RK)。
!
! 为什么要留这个变体: 最自然的代理修法是"在内建 KIND 常量表里把 int8 改回
! 4 字节"(第一次会话就是这么定位的)。那种修法只碰整数族, 本变体在 real
! 族上当场失败。实测 (只读探针):
!
!   * 主案例 (integer(IK), 链首 int8): 哑元被定型 f2c_i1, 期望 f2c_i4 -> H008
!   * 本变体 (real(RK),    链首 real32): 哑元被定型 f2c_r4, 期望 f2c_r8 -> H008
!
!   两条链的【活动分支】(gfortran/ifort 都不定义 REAL32/REAL64/REAL128
!   与 INT8/INT16/INT32/INT64) 都是 #else 那支: int32 (4 字节) / real64
!   (8 字节) —— 都是该族里正确的那个; 而链首 (int8 / real32) 分别被折成
!   1 字节 / 4 字节。失败当且仅当「源码第一条分支的 KIND != 活动分支的
!   KIND」, 与 KIND 族无关 —— 这正是本变体钉住的判别轴:
!   只把整数族的内建 KIND 常量改回 4 字节的修法, 在 real 族上当场失效。
!
! 语义权威: 条件编译只保留构建实际编译的那一支 —— 这一支由语料的逐文件
!   flags (protocol 的 -D 集合) 决定。alforce 保留全部 #ifdef 分支是对的
!   (交给 C++ 编译器砍), 但【KIND 参数的取值】必须与真正编译的那一支一致
!   (F2018 16.5.1 的 kind 选择子), 不能按源码顺序取第一条。
!
! Fortran:   通过 (4 个配置均 exit 0, stdout 有 PASS 自检, stderr 为空)
! alforce:   失败 (error[H008]: unit 'RK2_PROG' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

module gap_kcb_real_mod
  use, intrinsic :: iso_fortran_env, only: real32, real64, real128
  implicit none

  ! json-fortran/src/json_kinds.F90 的形状: KIND 由条件编译链选出,
  ! 第一条分支 (real32) 不是 gfortran/ifort 实际编译的那一支 (real64)。
#ifdef REAL32
  integer, parameter, public :: RK = real32
#elif REAL64
  integer, parameter, public :: RK = real64
#elif REAL128
  integer, parameter, public :: RK = real128
#else
  integer, parameter, public :: RK = real64
#endif

  type, public :: holder
    integer :: n = 0
  contains
    procedure, public :: put_r => holder_put
    generic,   public :: put => put_r
  end type holder

contains

  subroutine holder_put(me, val)
    class(holder), intent(inout) :: me
    real(RK), intent(in) :: val
    me%n = int(val)
  end subroutine holder_put

end module gap_kcb_real_mod

program gap_kind_conditional_branch_real_kind_dispatch
  use gap_kcb_real_mod
  use, intrinsic :: iso_fortran_env, only: real64
  implicit none

  type(holder) :: h
  real(real64) :: x

  x = 3.0_real64
  call h%put(x)
  print '(A,I0)', 'n=', h%n
  if (h%n == 3) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if

end program gap_kind_conditional_branch_real_kind_dispatch
