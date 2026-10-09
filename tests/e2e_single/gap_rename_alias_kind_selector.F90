! gap_rename_alias_kind_selector.F90 — 来源: benchmark/016-json-fortran
!   json-fortran/test/jf_test_33.F90   (call json%print(p_var_clone,int(output_unit,IK)))
!   json-fortran/src/json_module.F90   (use json_kinds, only: json_IK => IK, ...)
!
! 生产周期: test/jf_test_33.F90  失败: F2C_FAIL -> H008
!   error[H008]: unit 'TEST_33' contains an untyped expression (HirMemberAccess):
!                ExprTypeResolutionPass left cpp_type=None
!   同一机制在 016 全量转换中还命中 src/json_file_module.F90 / src/json_value_module.F90
!   / test/jf_test_12.F90 / test/jf_test_34.F90 等 (每个文件整体产不出 .cpp)。
!
! 根因: 一个【泛型 type-bound 引用】按实参的类型派发具体过程 (F2018 15.5.2.4),
!       而唯一判别实参的类型由内建类型转换的 KIND 选择子决定 (F2018 16.9.100:
!       INT(x, KIND) 的结果类型就是那个 kind)。选择子在这里是 USE 重命名别名
!       (use m, only: ik => json_ik) —— 一个【别名不是符号】的拼写:
!
!         app 单元里   ik        -> 找不到符号, eval_kind_constant 返回 None
!         全局作用域    json_ik   -> 就是那个 PARAMETER (cpp_type=f2c_i4)
!
!       ExprTypeResolutionPass 的 _conversion_intrinsic_type 把选择子交给
!       src/hir/const_expr.py 的 eval_kind_constant, 而它在 HirVariable 分支里
!       只做「原名查符号」(lookup_current -> lookup_global -> 内建模块 kind 表),
!       没有走别名解引用 (同一 pass 的 _symbol() 有这一步, const_expr 没有)。
!       别名查不到 -> 转换内建无类型 -> 判别实参无类型 -> 泛型选不出具体 ->
!       HirMemberAccess 留在 cpp_type=None -> H008, 整个文件产不出 .cpp。
!
! 实测 (只读插桩, 未改 src/):
!   m6 组织 (json_ik 声明在 kinds_mod, app 里 use kinds_mod, only: ik => json_ik):
!     eval_kind_constant(ik, gs)      = None       <- 别名拼写
!     eval_kind_constant(json_ik, gs) = 4          <- 原名
!     lookup_global('json_ik')        = HirSymbol(is_parameter=True, cpp_type=f2c_i4)
!   判别对照 (仅改一处, 其余不动):
!     直接写原名 json_ik   -> Generated, 0 error
!     直接写字面量 4       -> Generated, 0 error
!     同一别名但不进泛型派发 (纯赋值) -> 仍 H008(转换内建保持无类型),
!       但泛型派发是本案例要复现的那个终态错误。
!   ⇒ 失败当且仅当 KIND 选择子以【重命名别名】拼写。
!
! 边界: 别名与原名同形时 (app 里 use kinds_mod, only: ik => json_ik, 而 kinds_mod
!   自己也有个叫 ik 的符号) 不会失败 —— 唯一键若是偶合相等, 名字查表就"碰对了"。
!   本案例的判别轴既然是别名解引用, 就让别名与原名不同形, 避免这个偶合。
!
! 语义权威: 别名在 HIR 里不是符号, 它解析到原模块里的那个名字; 上游
!   ModuleUsePass 已经把这层映射记在 ctx.module_rename_map
!   ({(file_id, unit): {local: original}}), 由 expr_hir.resolve_rename 消费。
!   const_expr.eval_kind_constant 是「kind/length 常量求值」的唯一权威
!   (KindResolutionPass / CharLenResolutionPass / lowering 的 _intrinsic_kind_arg
!   都读它), 它就应当与别的读取方读同一张表。
!
! Fortran:   通过 (gfortran 编译并运行, stdout: N=1006)
! alforce:   失败 (error[H008]: unit 'gap_ras' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

module gap_ras_mod
  use, intrinsic :: iso_fortran_env, only: int32, int64
  implicit none
  private
  public :: json_ik, core

  ! The kind parameter whose NAME differs from the alias the caller uses
  ! (016: json_kinds' IK is re-exported by json_module as json_IK).
  integer, parameter :: json_ik = int32

  type, public :: core
     integer :: n = 0
   contains
     procedure :: pr_small
     procedure :: pr_big
     generic, public :: pr => pr_small, pr_big
  end type core

contains

  ! The two specifics differ ONLY in the integer kind of the one dummy
  ! (F2018 15.5.2.4), so the generic reference is placed by the KIND the
  ! conversion intrinsic names — and by nothing else.
  subroutine pr_small(me, iunit)
    class(core), intent(inout) :: me
    integer(int32), intent(in) :: iunit
    me%n = 1000 + iunit
  end subroutine pr_small

  subroutine pr_big(me, iunit)
    class(core), intent(inout) :: me
    integer(int64), intent(in) :: iunit
    me%n = 2000 + int(iunit)
  end subroutine pr_big

end module gap_ras_mod

program gap_ras
  use, intrinsic :: iso_fortran_env, only: output_unit
  ! ``ik`` is a USE-rename alias (F2018 R1111 only-list): the alias names a
  ! parameter of the module, and the alias itself is never a symbol.
  use gap_ras_mod, only: ik => json_ik, core
  implicit none
  type(core) :: c
  ! The discriminating actual's type is fixed by the selector's VALUE
  ! (16.9.100) and by nothing in the runtime domain.
  call c%pr(int(output_unit, ik))
  print '(A,I0)', 'N=', c%n
end program gap_ras
