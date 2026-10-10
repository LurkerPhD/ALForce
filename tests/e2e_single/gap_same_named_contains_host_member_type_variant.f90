! gap_same_named_contains_host_member_type_variant.f90
!
! 判别变体 —— 让"按名字挑宿主"的代理修法失败。
!
! 基案例 (gap_same_named_contains_host_member_type) 里两个宿主的同名局部类型
! 各有一个**成员名不同**的成员 (ta%x / tb%y), 被访问的成员名就能反指宿主。
! 于是下面这个**代理修法**照样通过它:
!
!     "两个同名宿主候选里, 挑声明了被访问**成员名**的那个"
!
! 本变体把判别轴钉在**单元身份**上: 两个宿主的同名局部 p 类型**都**叫成员 `v`,
! 只在 v 的**类型**上不同 ——
!   * host_a: p 是 type(ta), ta%v 是 type(na), na 有成员 w;
!   * host_b: p 是 type(tb), tb%v 是 type(nb), nb 有成员 z。
! 于是 `p%v` 这个名字在两个宿主的成员表里**都存在** —— "按成员名挑宿主"对该
! 一级无从判别; 真正的判据是**哪个单元在包含这个子程序**: a 侧内部过程访问
! `p%v%w`, b 侧访问 `p%v%z`。
!   * 身份正确 -> 各自命中自己宿主的类型, 转换/编译/运行全对;
!   * 按名字挑宿主 -> 两个内部过程都按**同一个**宿主解析: 取到 tb 时 a 侧
!     `p%v%w` 在 nb 里没有 w -> 成员类型留空 -> H008 (基案例的同一机制);
!     取到 ta 时 b 侧 `p%v%z` 在 na 里没有 z -> 同样 H008。
! 因此"按成员名挑宿主"的代理在此必失败, 只有按 (file, unit) 身份解析才通过。
!
! 与基案例的关系: 不是重复。基案例的两个宿主成员名不同, 名字本身可反指宿主;
! 本变体连成员名都相同, 只剩**单元身份**一条判别依据。
!
! Fortran 语义权威: 宿主关联是**单元身份**的函数 (F2018 19.3), 不是名字的函数。

module snchmtv_mod
  implicit none
  private
  public :: run_a, run_b

  type :: na
     integer :: w = 0
  end type na

  type :: nb
     integer :: z = 0
  end type nb

  type :: ta
     type(na) :: v
  end type ta

  type :: tb
     type(nb) :: v
  end type tb

contains

  ! ---- 宿主 A: 同名局部 p, 成员 v 是 type(na) --------------------
  subroutine run_a(out)
    integer, intent(out) :: out
    type(ta) :: p
    p%v%w = 11
    call inner()
    out = p%v%w
  contains
    subroutine inner()
      ! <== 宿主链取成 host_b 时: p%v 是 type(nb), 没有 w -> H008
      print '(A,I0)', 'a: p%v%w=', p%v%w
    end subroutine inner
  end subroutine run_a

  ! ---- 宿主 B: 同名局部 p, 成员 v 是 type(nb) --------------------
  subroutine run_b(out)
    integer, intent(out) :: out
    type(tb) :: p
    p%v%z = 22
    call inner()
    out = p%v%z
  contains
    subroutine inner()
      ! <== 宿主链取成 host_a 时: p%v 是 type(na), 没有 z -> H008
      print '(A,I0)', 'b: p%v%z=', p%v%z
    end subroutine inner
  end subroutine run_b

end module snchmtv_mod

program gap_same_named_contains_host_member_type_variant
  use snchmtv_mod, only: run_a, run_b
  implicit none
  integer :: a, b
  a = 0
  b = 0
  call run_a(a)
  call run_b(b)
  print '(A,I0)', 'a=', a
  print '(A,I0)', 'b=', b
  if (a == 11 .and. b == 22) then
     print '(A)', 'SELF-CHECK PASS'
  else
     print '(A)', 'SELF-CHECK FAIL'
  end if
end program gap_same_named_contains_host_member_type_variant
