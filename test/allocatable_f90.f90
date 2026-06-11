! ALLOCATABLE arrays with ALLOCATE, DEALLOCATE, and STAT=
program test_allocatable
  implicit none

  ! Local allocatable arrays
  real, allocatable :: work(:)
  integer :: istat
  integer :: i

  ! Basic ALLOCATE
  allocate(work(5))
  do i=1,5
    work(i) = real(i)
  enddo
  write(6, '(5f6.1)') work
  deallocate(work)

  ! ALLOCATE with STAT=
  allocate(work(3), stat=istat)
  if (istat /= 0) then
    write(6, '(a)') 'Allocation failed'
  else
    work = (/100.0, 200.0, 300.0/)
    write(6, '(3f6.1)') work
  endif
  deallocate(work)
end program test_allocatable
