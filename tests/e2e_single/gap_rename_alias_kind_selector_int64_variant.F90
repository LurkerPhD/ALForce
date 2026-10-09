! gap_rename_alias_kind_selector_int64_variant.F90 — 判别变体
!   同 gap_rename_alias_kind_selector 的根因 (KIND 选择子以 USE 重命名别名拼写,
!   别名不是符号, 求值器解引用不到), 但把【别名解析到哪个 kind】钉死成
!   判别轴: 别名指向 int64, 而文件默认整数宽度与之不同。
!
! 判别对象: 「选择子解析不出来时, 回退到本文件默认宽度」的代理修法。
!   该代理在 gap_rename_alias_kind_selector 上【恰好通过】—— 那里的别名
!   (json_ik = int32) 就等于 i4 配置的默认宽度, 选中的具体过程一样, N 也对。
!   本变体让别名 = int64:
!     权威修法 (别名解引用 -> json_ik = 8)   -> pr_big  -> N=2006 (4 配置一致)
!     代理修法 (回退本文件默认宽度)           -> i4 配置 width=4 -> pr_small
!                                                                 -> N=1006 ⇒ DIFF
!   Fortran 参考是 2006, 与编译标志无关 (两个具体过程都用显式 kind 声明),
!   所以代理修法在 i4 配置上与参考不符, 本变体专门把它打回。
!
! 语义权威: 结果类型由选择子的【值】决定 (F2018 16.9.100), 而选择子的值是
!   它命名的那个实体 —— 别名的值就是原模块里 json_ik 的值。任何"解析不到就
!   取默认"的路径都是把"未知"伪装成"已知", H008 的存在正是为了禁止它。
!
! Fortran:   通过 (gfortran/ifort 编译并运行, stdout: N=2006)
! alforce:   通过 (修复后; 回退默认宽度的代理修法在 i4 配置上输出 N=1006)

module gap_rasv_mod
  use, intrinsic :: iso_fortran_env, only: int32, int64
  implicit none
  private
  public :: json_ik, core

  ! The kind the alias names is int64 — deliberately NOT the i4 build's
  ! default integer width, so "resolve the alias" and "take the default"
  ! pick different specifics.
  integer, parameter :: json_ik = int64

  ! ``core`` is already granted access by the PUBLIC statement above; a
  ! second access-spec on its definition would be non-conforming (F2018
  ! C861: an access-id shall not have PUBLIC/PRIVATE specified in its own
  ! declaration) — gfortran accepts it under -std=legacy, ifort does not.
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

end module gap_rasv_mod

program gap_rasv
  use, intrinsic :: iso_fortran_env, only: output_unit
  ! ``ik`` is a USE-rename alias for a parameter that is int64: the value of
  ! the selector — and therefore the specific the generic reference selects —
  ! is fixed by json_ik's declaration, never by the build's default width.
  use gap_rasv_mod, only: ik => json_ik, core
  implicit none
  type(core) :: c
  call c%pr(int(output_unit, ik))
  print '(A,I0)', 'N=', c%n
end program gap_rasv
