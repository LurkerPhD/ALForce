! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr119836_3.f90
! Red: CPP_BUILD_FAIL -- cluster intrinsic-as-external
! Root cause (triage): a builtin is used as a procedure name that is
! undeclared or has the wrong arity: ‘bar_’ was not declared in this
! scope; did you mean ‘bar’?
! ------------------------------------------------------------------------

!
! { dg-do run }
!
! PR fortran/119836
!
program p
   implicit none
   integer, parameter :: n = 4
   integer :: i
   integer :: y(n), x(n)
   x = [(i,i=1,n)]
   do concurrent (i=1:n)
      call bar(x, y)
   end do
   if (any(x /= y)) stop 1
   x = 2 * x
   do concurrent (i=1:n)
      block
         call bar(x, y)
      end block
   end do
   if (any(x /= y)) stop 1

   contains
      elemental subroutine bar(x, y)
         integer, intent(in) :: x
         integer, intent(out) :: y
         y = x
      end subroutine
end program p
