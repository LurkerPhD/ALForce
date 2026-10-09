! gap_kind_conditional_branch_generic_dispatch.F90
!   来源: benchmark/016-json-fortran
!     json-fortran/src/json_kinds.F90   (IK 由 #ifdef INT8/#elif INT16/...
!                                        /#else int32 链选出)
!     json-fortran/src/json_value_module.F90 (generic,public :: info =>
!                                        json_info; json_info 的 var_type /
!                                        n_children 都声明为 integer(IK))
!     json-fortran/test/jf_test_14.F90  (call json%info(p,var_type=var_type,
!                                        name=str) — RENAME 里那条 H008)
!
! 生产周期: test/jf_test_14.F90  失败: F2C_FAIL -> H008
!   error[H008]: unit 'RENAME' contains an untyped expression
!                (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None
!
! 根因: 条件编译链里选出的 KIND 参数, 取值来自**不是构建实际编译的那一支**。
!       alforce 不求值 #ifdef (设计如此: 全部分支原样带过, 砍分支交给 C++
!       编译器), 于是同一个 parameter 在链里被声明多次。实测 (只读探针, 未改
!       src/): 当右值是【KIND 名】(int8/int32/real32... 这种, 本案例与
!       json_kinds 的形状) 时, **源码顺序的第一条声明胜出**:
!
!         #ifdef INT8
!           integer,parameter,public :: IK = int8    <- alforce 取这一条
!         #elif INT16 ... #elif INT32 ... #else
!           integer,parameter,public :: IK = int32
!         #endif
!
!       gfortran/ifort 未定义 INT8/INT16/INT32/INT64 -> 取 #else, IK = int32
!       (4 字节); alforce 取第一条 -> IK = int8 (1 字节)。
!       于是泛型 specific 的哑元 `integer(IK)` 被定型成 f2c_i1, 而实参是
!       4 字节 -> 类型身份不等 -> _params_match 不成立 -> 没有 specific 命中
!       -> `h%info` 这个 type-bound 引用留在 cpp_type=None -> H008 ->
!       整个单元产不出 .cpp。
!       (实测: 生产语料里 json_kinds 的 IK 今天仍被折成 1 字节 ——
!        json_info 的 `integer(IK) :: var_type` 哑元读出来是 f2c_i1。)
!
!   判别对照 (均实测, 只读):
!     * 链首写 int32 (即链首 == 活动分支) -> 转换成功;
!     * 链首写 int64 -> 哑元变 f2c_i8 -> 仍失败;
!     * 右值改为【常量】而非 KIND 名 (1/2/4/8) -> 转换成功 —— 常量形态走的是
!       另一条"后声明胜出"的路径, 不是本案例的形状。
!       => 本形状下失败当且仅当「源码第一条分支的 KIND != 活动分支的 KIND」。
!
! 语义权威: 条件编译只保留构建实际编译的那一支 —— 这一支由语料的 per-file
!   flags (protocol 的 -D 集合) 决定。alforce 保留全部分支是对的 (交给 C++
!   编译器砍), 但【KIND 参数的取值】必须与构建真正编译的那一支一致
!   (F2018 16.5.1 的 kind 选择子), 不能按源码顺序取第一条。
!
! Fortran:   通过 (4 个配置均 exit 0, stdout 有 PASS 自检, stderr 为空)
! alforce:   失败 (error[H008]: unit 'GAP_KIND_CONDITIONAL_BRANCH_GENERIC_DISPATCH'
!                   contains an untyped expression (HirMemberAccess):
!                   ExprTypeResolutionPass left cpp_type=None)

module gap_kcb_mod
  use, intrinsic :: iso_fortran_env, only: int8, int16, int32, int64
  implicit none

  ! json-fortran/src/json_kinds.F90 的形状: KIND 由条件编译链选出,
  ! 第一条分支不是构建实际编译的那一支。
#ifdef INT8
  integer, parameter, public :: IK = int8
#elif INT16
  integer, parameter, public :: IK = int16
#elif INT32
  integer, parameter, public :: IK = int32
#elif INT64
  integer, parameter, public :: IK = int64
#else
  integer, parameter, public :: IK = int32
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

end module gap_kcb_mod

program gap_kind_conditional_branch_generic_dispatch
  use gap_kcb_mod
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

end program gap_kind_conditional_branch_generic_dispatch
