! gap_generic_sibling_proc_dummy_renamed_specific_variant.f90
!   判别变体 of gap_generic_sibling_proc_dummy_scalar_actual (之三).
!
! 判别轴: generic 里那个【带 procedure 哑元的具体过程是重命名绑定】
!   (`procedure :: put_cb => put_cb_impl`), 于是 generic 的名字表里写的是
!   绑定名 put_cb, 而真正被调用的过程名是 put_cb_impl。
!
! 权威修复 (src/hir/call_args.py::binding_dummy_lists) 把每个具体绑定解析到
!   它绑定的【过程名】再比对本次派发的过程 —— F2018 R751: generic 列出的是
!   绑定名, 过程是那个绑定绑定的那一个。
!
! 被否证的【代理修法】: 「把 bound_target 拿去和 generic/binding 自己声明的
!   名字表比对」—— 当派发落在重命名的具体上时, bound_target 是 put_cb_impl,
!   而声明的名字表里只有 put_cb, 于是【正确的那一个具体被丢弃】, 引用退回
!   按位置匹配的兄弟 (或没有候选), 实参被当值传递 —— 生成
!   `put_scalar(&o, &my_cb_, nullptr)`: 既传错过程, 又把过程名当标量取址。
!
! 对照: 主案例的两个具体都没有重命名 (绑定名 == 过程名), 因此无法区分
!   「按过程名解析」与「按绑定名比对」; 本变体重命名了带 procedure 哑元的
!   那个具体, 专门区分这两者。
!
! Fortran:   通过 (gfortran 编译并 exit 0, stdout PASS, stderr 空)
! alforce:   修复前失败 (派发到错的具体过程)

module gap_gspdrs_mod
  implicit none

  abstract interface
     subroutine cb_iface(i, count)
       implicit none
       integer, intent(in) :: i, count
     end subroutine cb_iface
  end interface

  type :: holder
     integer :: stored = 0
   contains
     procedure :: put_scalar
     procedure :: put_cb_impl
     procedure :: put_cb => put_cb_impl
     generic :: put => put_scalar, put_cb
  end type holder

  integer :: hits = 0

contains

  subroutine put_scalar(self, v, found)
    class(holder), intent(inout) :: self
    integer, intent(in) :: v
    logical, intent(out), optional :: found
    self%stored = v
    if (present(found)) found = .true.
  end subroutine put_scalar

  subroutine put_cb_impl(self, cb)
    class(holder), intent(inout) :: self
    procedure(cb_iface) :: cb
    call cb(1, 2)
  end subroutine put_cb_impl

  subroutine my_cb(i, count)
    integer, intent(in) :: i, count
    hits = hits + i + count
  end subroutine my_cb

end module gap_gspdrs_mod

program gap_gspdrs_prog
  use gap_gspdrs_mod
  implicit none
  type(holder) :: o

  call o%put(my_cb)

  if (hits == 3) then
     print '(A)', 'PASS: renamed specific reached by a procedure actual'
  else
     print '(A,I0)', 'FAIL: ', hits
  end if
end program gap_gspdrs_prog
