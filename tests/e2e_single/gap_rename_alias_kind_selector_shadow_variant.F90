! gap_rename_alias_kind_selector_shadow_variant.F90 — 判别变体
!
! 判别轴: USE 重命名别名【不可能被同名的局部声明遮蔽】。
!
!   use gap_ras_shadow_mod, only: z => ik_orig
!
! 别名 z 指向模块里声明的 ik_orig; 引用单元自己另有一个同名
! (integer, parameter :: ik_orig = int64) 的【不同实体】。Fortran 语义下 z
! 仍然解析到【模块的】ik_orig, 与局部同名物无关 —— 别名只出现在 ONLY 列表里,
! 它不是符号, 也不会被本单元任何声明遮蔽。这正是别名与普通 USE 导入的区别:
! 普通导入 { 局部同名声明必然胜出 } (F2018 19.3.1), 重命名别名无此规则
! (同一断言在 lowering 侧的生成码文本: tests/codegen_check_multi/renamed_value_alias_resolves_to_the_imported_entity 与 .../non_renamed_import_still_obeys_the_shadow_rule)。
!
! 为什么需要这个变体: 最常见的代理写法是「把别名解引用成【裸原名】, 再按名字
!   解析」。解引用后的按名解析对本单元作用域优先, 于是抓到那个同名局部
!   (ik_orig = int64), 泛型派发选错具体过程。
!   权威写法: 别名解引用后落在【模块作用域】(gs.lookup_global), 局部同名物
!   不参与。
!
! 参考输出 (gfortran/ifort × i4/i8 一致): N=1006
!   模块 ik_orig = int32 ⇒ pr_small; 代理修法抓到 ik_orig = int64 ⇒ pr_big
!   ⇒ N=2006 ⇒ DIFF。
!
! Fortran: 通过 (stdout: N=1006)
! alforce: 通过 (修复后; 代理修法产出 pr_big ⇒ N=2006)

module gap_ras_shadow_mod
  use, intrinsic :: iso_fortran_env, only: int32, int64
  implicit none
  private
  public :: ik_orig, core

  ! The module's OWN parameter: its kind — not its name — is what the alias
  ! denotes.
  integer, parameter :: ik_orig = int32

  type :: core
     integer :: n = 0
   contains
     procedure :: pr_small
     procedure :: pr_big
     generic, public :: pr => pr_small, pr_big
  end type core

contains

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

end module gap_ras_shadow_mod

program gap_ras_shadow
  use, intrinsic :: iso_fortran_env, only: int64, output_unit
  use gap_ras_shadow_mod, only: z => ik_orig, core
  implicit none

  ! A same-spelled LOCAL declaration — a DIFFERENT entity from the module's
  ! ik_orig, and one the alias ``z`` must not bind to.
  integer, parameter :: ik_orig = int64

  type(core) :: c
  ! The local exists to be the entity a name-only dereference would bind;
  ! the answer below must come from the MODULE's ik_orig regardless.
  call c%pr(int(output_unit, z))
  print '(A,I0)', 'N=', c%n
end program gap_ras_shadow
