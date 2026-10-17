! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / proc_ptr_comp_18.f90
! Red: CPP_BUILD_FAIL -- cluster intrinsic-as-external
! Root cause (triage): a builtin is used as a procedure name that is
! undeclared or has the wrong arity: ‘add_’ was not declared in this
! scope; did you mean ‘add’?
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR 41139: [4.5 Regression] a procedure pointer call as actual argument
!
! Contributed by Janus Weil <janus@gcc.gnu.org>

PROGRAM test

 type :: t
   PROCEDURE(add), POINTER, nopass :: f
 end type
 type(t) :: o
 logical :: g

 o%f => add
 g=greater(4.,o%f(1.,2.))
 if (.not. g) STOP 1

CONTAINS

 REAL FUNCTION add(x,y)
   REAL, INTENT(in) :: x,y
   add = x+y
 END FUNCTION add

 LOGICAL FUNCTION greater(x,y)
   REAL, INTENT(in) :: x, y
   print *,"greater:",x,y
   greater = (x > y)
 END FUNCTION greater

END PROGRAM test

