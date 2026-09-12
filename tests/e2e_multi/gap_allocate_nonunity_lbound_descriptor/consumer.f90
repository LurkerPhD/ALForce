! gap_allocate_nonunity_lbound_descriptor — ALLOCATE with an explicit
! non-unity lower bound on a module array, then index it FROM that bound.
!
! ``resize`` sizes the storage; the lower bound has to be carried separately
! or ``lvec(nrow1)`` addresses element nrow1-1 and walks off the front.
subroutine consume(nrow1, nrow2, ok)
  use arr_m
  implicit none
  integer, intent(in) :: nrow1, nrow2
  integer, intent(out) :: ok
  integer :: i, ierr
  ok = 0
  allocate(lvec(nrow1:nrow2), stat=ierr)
  if (ierr /= 0) return
  do i = nrow1, nrow2
    lvec(i) = .true.
  end do
  allocate(rvec(nrow1:nrow2), stat=ierr)
  if (ierr /= 0) return
  rvec(nrow1) = 1.5d0
  rvec(nrow2) = 2.5d0
  if (lvec(nrow1) .and. lvec(nrow2)) then
    if (rvec(nrow1) == 1.5d0 .and. rvec(nrow2) == 2.5d0) ok = 1
  end if
end subroutine consume
