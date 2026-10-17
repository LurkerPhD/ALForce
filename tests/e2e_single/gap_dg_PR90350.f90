! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / PR90350.f90
! Red: LINK_FAIL -- cluster intrinsic-as-external
! Root cause (triage): an intrinsic/whole-array builtin is emitted as a
! call to an external procedure: lbound_
! ------------------------------------------------------------------------

! { dg-do compile }
!
! Test the fix for PR90350
!
! Contributed by  <urbanjost@comcast.net>
!

program artificial
implicit none
integer :: arr(-10:10)
   call asub(arr,size(arr))
end program artificial
subroutine asub(arr,n)
integer,intent(in) :: arr(*)
integer,intent(in) :: n
   write(*,*)'UPPER=',ubound(arr(:n))
   write(*,*)'LOWER=',lbound(arr(:n))
   write(*,*)'SIZE=',size(arr(:n))
end subroutine asub
