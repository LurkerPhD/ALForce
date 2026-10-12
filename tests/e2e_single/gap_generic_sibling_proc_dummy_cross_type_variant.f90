! gap_generic_sibling_proc_dummy_cross_type_variant.f90
!   判别变体 of gap_generic_sibling_proc_dummy_scalar_actual (之二).
!
! 判别轴: 【成员名相同的另一个类型】也有一个绑定叫 get, 而它是非泛型的、
!   且它自己的 procedure(iface) 哑元就落在第 1 个位置。
!
! 权威修复 (src/hir/call_args.py::binding_dummy_lists) 读的是【本次引用
!   派发到的那一个过程】: 该过程必须属于本引用的那个绑定, 由
!   via.bound_target (ExprTypeResolutionPass 记录) 与每个候选绑定自己
!   reachable 的过程名表比对后决定。
!
! 被否证的【代理修法】: 「取该绑定自己的 target/via 上的 bound_target,
!   看它是否在 binding 声明过的名字里」—— 对一个【非泛型】绑定, 它自己的
!   target 就是答案, 这个判据恒真, 于是无关类型 tb 的 procedure 哑元照样
!   被算进本次调用的候选表, INTEGER 实参又被判成代码地址
!   (生成 `reinterpret_cast<void*>(&vv_)`)。
!
! 对照: 主案例只有【一个】类型带 get 绑定, 因此无法区分「按本次派发的过程
!   过滤」与「按绑定自身的声明过滤」; 本变体把同名绑定放到第二个类型上,
!   专门区分这两者。
!
! Fortran:   通过 (gfortran 编译并 exit 0, stdout PASS, stderr 空)
! alforce:   修复前失败 (生成未声明符号 &vv_ -> CPP_BUILD_FAIL)

module gap_gspdct_mod
  implicit none

  abstract interface
     subroutine cb_iface(element)
       implicit none
       integer, intent(in) :: element
     end subroutine cb_iface
  end interface

  type :: ta
     integer :: stored = 0
   contains
     procedure :: ga_scalar
     procedure :: ga_arr
     generic :: get => ga_scalar, ga_arr
  end type ta

  ! 同名成员 get, 另一个类型, 非泛型, 且它自己的哑元也是 procedure ——
  ! 用来检验「按本次派发的过程过滤」而不是「按绑定自身声明过滤」。
  type :: tb
     integer :: stored = 0
   contains
     procedure :: get_cb
  end type tb

contains

  subroutine ga_scalar(self, val, found)
    class(ta), intent(inout) :: self
    integer, intent(out) :: val
    logical, intent(out), optional :: found
    val = 42
    if (present(found)) found = .true.
  end subroutine ga_scalar

  subroutine ga_arr(self, cb)
    class(ta), intent(inout) :: self
    procedure(cb_iface) :: cb
    call cb(self%stored)
  end subroutine ga_arr

  subroutine get_cb(self, cb)
    class(tb), intent(inout) :: self
    procedure(cb_iface) :: cb
    call cb(self%stored)
  end subroutine get_cb

end module gap_gspdct_mod

program gap_gspdct_prog
  use gap_gspdct_mod
  implicit none
  type(ta) :: a
  integer :: vv
  logical :: found

  vv = 0
  found = .false.
  call a%get(vv, found)

  if (vv == 42 .and. found) then
     print '(A)', 'PASS: same-named binding on another type does not leak its procedure dummy'
  else
     print '(A,I0,L2)', 'FAIL: ', vv, found
  end if
end program gap_gspdct_prog
