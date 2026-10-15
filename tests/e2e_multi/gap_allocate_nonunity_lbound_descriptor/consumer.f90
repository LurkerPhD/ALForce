! gap_allocate_nonunity_lbound_descriptor — ALLOCATE with an explicit
! non-unity lower bound on a module array, then index it FROM that bound and
! walk it WHOLE.
!
! ``resize`` sizes the storage; the lower bound has to be carried separately
! or ``lvec(nrow1)`` addresses element nrow1-1 and walks off the front.  The
! upper bound has to move WITH it: the descriptor's extent IS
! ``ubound - lbound + 1``, so shifting the lower bound alone changes the
! SIZE — ``ALLOCATE(rvec(0:9))`` would report SIZE 11 over a 10-element
! block and the whole-array assignment below would write element 11 off the
! end (ASan: heap-buffer-overflow WRITE of size 8, 0 bytes past the 80-byte
! block).  The whole-array assignments and the SIZE checks are that arm;
! the element accesses are the bound-shift arm.
subroutine consume(nrow1, nrow2, ok)
  use arr_m
  implicit none
  integer, intent(in) :: nrow1, nrow2
  integer, intent(out) :: ok
  integer :: i, ierr
  ok = 0
  allocate(lvec(nrow1:nrow2), stat=ierr)
  if (ierr /= 0) return
  lvec = .false.          ! whole-array assignment: walks SIZE(lvec) elements
  do i = nrow1, nrow2
    lvec(i) = .true.
  end do
  allocate(rvec(nrow1:nrow2), stat=ierr)
  if (ierr /= 0) return
  rvec = 0.5d0            ! whole-array assignment: walks SIZE(rvec) elements
  rvec(nrow1) = 1.5d0
  rvec(nrow2) = 2.5d0
  if (lvec(nrow1) .and. lvec(nrow2)) then
    if (rvec(nrow1) == 1.5d0 .and. rvec(nrow2) == 2.5d0) ok = 1
  end if
  if (size(lvec) == nrow2 - nrow1 + 1) ok = ok + 1
  if (size(rvec) == nrow2 - nrow1 + 1) ok = ok + 1
  ! Release before returning: consume is called twice, and a second ALLOCATE
  ! of an already-allocated variable is an error (STAT != 0), not a resize.
  deallocate(lvec, stat=ierr)
  deallocate(rvec, stat=ierr)
end subroutine consume
