! gap_generic_sibling_proc_dummy_module_var_variant.f90
!   形状变体 of gap_generic_sibling_proc_dummy_scalar_actual.
!
! 与主案例的差别只有一处: 实参是一个【模块变量 shared_val】, 不是调用单元
!   自己声明的 INTEGER vv。判别轴因此是「本次调用绑定的哑元」而不是「实参
!   长什么样」。
!
! 权威修复 (src/hir/call_args.py::binding_dummy_lists) 读的是【本次派发到
!   的那个具体过程】的哑元表 —— 经 src/hir/bindings.py::bound_target 取到
!   (ExprTypeResolutionPass 记录、lowering 也据以发射的那一个答案)。
!   参考编译器把该实参关联到 get_scalar 的第 1 个哑元 INTEGER VAL —— 不是
!   兄弟 get_array 的 procedure(cb_iface) CB —— 所以它按值传递。
!
! 本变体用来挡住只对「主案例那种形状」生效的修法: 任何把判据建在
!   实参自身外观(名字、是否为本单元局部声明)上的修法都必须在这第二种
!   形状上同样给出 &shared_val, 而不是把 INTEGER 实参当代码地址。
!   (实测: 修复前生成 `reinterpret_cast<void*>(&shared_val_)` —— 一个任何
!   单元都不定义的符号, 与主案例的 `&vv_` 是同一个病灶。)
!
! Fortran:   通过 (gfortran 编译并 exit 0, stdout PASS, stderr 空)
! alforce:   修复前失败 (生成未声明符号 -> CPP_BUILD_FAIL)

module gap_gspdmv_mod
  implicit none

  abstract interface
     subroutine cb_iface(element)
       implicit none
       integer, intent(in) :: element
     end subroutine cb_iface
  end interface

  type :: getter_t
     integer :: stored = 0
   contains
     procedure :: get_scalar
     procedure :: get_array
     generic :: get => get_scalar, get_array
  end type getter_t

  ! 模块变量: 调用单元对它没有任何局部声明, 这正是判别本变体所要的。
  integer :: shared_val = 7

contains

  subroutine get_scalar(self, val, found)
    class(getter_t), intent(inout) :: self
    integer, intent(out) :: val
    logical, intent(out), optional :: found
    val = shared_val * 6
    if (present(found)) found = .true.
  end subroutine get_scalar

  ! 兄弟具体过程: 它的 procedure 哑元就是让合并哑元表里出现代码地址的那个。
  subroutine get_array(self, cb)
    class(getter_t), intent(inout) :: self
    procedure(cb_iface) :: cb
    call cb(self%stored)
  end subroutine get_array

end module gap_gspdmv_mod

program gap_gspdmv_prog
  use gap_gspdmv_mod
  implicit none
  type(getter_t) :: g
  logical :: found

  found = .false.
  call g%get(shared_val, found)

  if (shared_val == 42 .and. found) then
     print '(A)', 'PASS: module-variable actual through a generic with a procedure-dummy sibling'
  else
     print '(A,I0,L2)', 'FAIL: ', shared_val, found
  end if
end program gap_gspdmv_prog
