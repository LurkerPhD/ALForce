subroutine sub
  use mod, only: ep, grid
  implicit none
  integer :: i
  if (.not. allocated(grid)) allocate(grid(2,2))
  do i = 1, 4
     grid(i,1) = i * 10
  end do
  ep%a = 7
  ep%b = 8
end subroutine sub
