! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / proc_ptr_5.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘x’ was not declared in this scope; did you mean ‘x_’?
! ------------------------------------------------------------------------

! { dg-do run }
!
! NULL() initialization for PROCEDURE POINTERS
!
! Contributed by Tobias Burnus <burnus@gcc.gnu.org>

program main
implicit none
call test(.true.)
call test(.false.)

contains

integer function hello()
 hello = 42
end function hello

subroutine test(first)
 logical :: first
 integer :: i
 procedure(integer), pointer :: x => null()

 if(first) then
  if(associated(x)) STOP 1
  x => hello
 else
  if(.not. associated(x)) STOP 2
  i = x()
  if(i /= 42) STOP 3
 end if
 end subroutine test

end program main
