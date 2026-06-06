! ALLOCATABLE arrays with ALLOCATE and DEALLOCATE
module alloc_mod
  implicit none
contains

  subroutine fill_array(arr, n)
    integer, intent(in) :: n
    real, allocatable, intent(out) :: arr(:)
    allocate(arr(n))
    do i=1,n
      arr(i) = real(i * i)
    enddo
  end subroutine fill_array

  subroutine print_array(arr, n)
    integer, intent(in) :: n
    real, intent(in) :: arr(n)
    write(6, '(5f6.1)') arr
  end subroutine print_array

end module alloc_mod

program test_allocatable
  use alloc_mod
  implicit none

  ! Local allocatable array
  real, allocatable :: work(:)
  integer :: istat

  ! Basic ALLOCATE
  allocate(work(5))
  do i=1,5
    work(i) = real(i)
  enddo
  call print_array(work, 5)
  deallocate(work)

  ! ALLOCATE with STAT=
  allocate(work(3), stat=istat)
  if (istat /= 0) then
    write(6, '(a)') 'Allocation failed'
  else
    work = (/100.0, 200.0, 300.0/)
    call print_array(work, 3)
  endif
  deallocate(work)

  ! Multi-dimensional allocatable
  real, allocatable :: mat(:,:)
  allocate(mat(2, 3))
  do j=1,3
    do i=1,2
      mat(i,j) = real(i + j * 10)
    enddo
  enddo
  write(6, '(2f6.1)') mat
  deallocate(mat)

  ! Allocatable as subroutine result
  real, allocatable :: result(:)
  call fill_array(result, 4)
  call print_array(result, 4)
  deallocate(result)
end program test_allocatable
