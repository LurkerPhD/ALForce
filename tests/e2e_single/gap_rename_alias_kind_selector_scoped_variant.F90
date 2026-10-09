! gap_rename_alias_kind_selector_scoped_variant.F90 — 判别变体 2
!   同 gap_rename_alias_kind_selector 的根因 (KIND 选择子以 USE 重命名别名拼写),
!   但钉住【别名只作用于引用方写下的那个名字】这一半。
!
! 判别对象: 「把引用方的别名表一路带进被引用常量的初始化式」的修法。
!   常量 c 的初始化式 `b` 是【定义模块】作用域里的拼写, 定义它的模块自有一个
!   b (=8); 而引用方的 only-list 把本地名 b 重命名成 a。若求值时把引用方的
!   别名表带进 c 的初始化式, `b` 就会被改写成 `a` = 4:
!     权威修法 (递归进初始化式时丢掉别名表): c = 8 -> pr_big -> N=2006
!     代理修法 (别名表带进递归)             : c = 4 -> pr_small -> N=1006 ⇒ DIFF
!   本变体是"代词性"检查: 别名是【引用点】的拼写规则, 不是全局文本替换。
!
! 语义权威: 别名的解析发生在使用它的那个作用域 (F2018 8.4.1.2 的 use
!   association 是逐单元的), 而常量初始化式里的名字解析在【声明它的模块】
!   的作用域 —— 两个作用域的名字表不是同一张。把引用方的表带过去, 就是把
!   一个作用域的拼写规则套到另一个作用域的文本上。
!
! Fortran:   通过 (gfortran/ifort 编译并运行, stdout: N=2006)
! alforce:   通过 (修复后; 把别名表带进初始化式的版本输出 N=1006)

module gap_rass_mod
  use, intrinsic :: iso_fortran_env, only: int32, int64
  implicit none
  private
  ! ``b`` is the DEFINING module's own name, and ``c``'s initializer refers
  ! to it in THIS scope.  The caller below happens to rename its own local
  ! ``b`` to something else — a coincidence of spellings, not a meaning.
  integer, parameter :: a = int64
  integer, parameter :: b = int32
  integer, parameter :: c = b
  public :: a, b, c, core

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

end module gap_rass_mod

program gap_rass
  use, intrinsic :: iso_fortran_env, only: output_unit
  ! ``ik`` denotes the module's ``c``, whose value came from the module's own
  ! ``a`` (int64).  The caller's local ``b`` is a rename of the module's ``a``
  ! — deliberately colliding with the spelling ``c``'s initializer uses in
  ! the module's scope, which must NOT be reinterpreted here.
  use gap_rass_mod, only: ik => c, b => a, core
  implicit none
  type(core) :: x
  call x%pr(int(output_unit, ik))
  print '(A,I0)', 'N=', x%n
end program gap_rass
