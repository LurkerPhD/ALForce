! A CONTAINS (internal) procedure assigned to a procedure-pointer COMPONENT.
!
! An internal procedure is lowered to a C++ lambda, not to a linker symbol,
! so the code address stored in the ``void*`` member must be the closure's
! own (``f2c::proc_address``).  Taking the ABI symbol instead
! (``&F2C_ABI_PROC(triple)``) named a symbol no scope defines:
!   'triple_' was not declared in this scope; did you mean 'triple'?
!
! The call goes through the CALL statement form (the expression form of a
! component call is a separate lowering).
program contained_proc_pointer_component
  implicit none
  abstract interface
     subroutine iface(i, o)
       integer, intent(in) :: i
       integer, intent(out) :: o
     end subroutine iface
  end interface
  type holder
     procedure(iface), pointer, nopass :: f
  end type holder
  type(holder) :: h
  integer :: r
  h%f => triple
  call h%f(4, r)
  if (r /= 12) stop 1
  print *, r
contains
  subroutine triple(i, o)
    integer, intent(in) :: i
    integer, intent(out) :: o
    o = 3 * i
  end subroutine triple
end program contained_proc_pointer_component
