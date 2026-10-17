! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / proc_ptr_comp_5.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): invalid conversion from ‘void*’ to ‘f2c_i4’ {aka
! ‘int’} [-fpermissive]
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR39630: Fortran 2003: Procedure pointer components.
!
! Nested types / double component references.
!
! Contributed by Janus Weil <janus@gcc.gnu.org>

abstract interface
  subroutine as
  end subroutine
  integer function af()
  end function
end interface

type :: t1
  procedure(as), pointer, nopass :: s
  procedure(af), pointer, nopass :: f
end type

type :: t2
  type(t1) :: c
end type

type(t2) :: x
integer :: j = 0

x%c%s => is
call x%c%s
if (j/=5) STOP 1

x%c%f => if
j=x%c%f()
if (j/=42) STOP 2

contains

subroutine is
  j = 5
end subroutine

integer function if()
  if = 42
end function

end

