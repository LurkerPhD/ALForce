! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr119836_1.f90
! Red: LINK_FAIL -- cluster intrinsic-as-external
! Root cause (triage): an intrinsic/whole-array builtin is emitted as a
! call to an external procedure: shiftl_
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
   do concurrent (i=1:n)
      x(i) = shiftl (i,1)     ! accepted
      block
         y(i) = shiftl (i,1)  ! wrongly rejected
      end block
   end do
   if (any(x /= y)) stop 1
end program p
