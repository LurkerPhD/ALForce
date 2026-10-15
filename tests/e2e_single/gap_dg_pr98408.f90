! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr98408.f90
! Red: CONVERT_FAIL -- cluster lowering-failed
! Root cause (triage): HIR lowering failed (E030)
! ------------------------------------------------------------------------

! { dg-do run }
!
! Contributed by Thomas Koenig  <tkoenig@gcc.gnu.org>
!
program main
  character (len=:), allocatable :: a(:)
  allocate (character(len=10) :: a(5))
  if (sizeof(a) .ne. 50) stop 1
  deallocate (a)
end program main
