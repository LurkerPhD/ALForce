! Named EXIT and CYCLE (loop control with labels)
program test_exit_cycle_named
  implicit none
  integer :: i, j

  ! Named loop with EXIT
  outer: do i=1,5
    inner: do j=1,5
      if (i * j > 10) exit outer  ! exit the outer loop
      write(6, '(2i3)') i, j
    enddo inner
  enddo outer

  write(6, '(a)') '---'

  ! Named loop with CYCLE
  outer2: do i=1,5
    do j=1,5
      if (j > i) cycle outer2   ! skip rest of outer iteration
      write(6, '(2i3)') i, j
    enddo
  enddo outer2

  write(6, '(a)') '---'

  ! Nested named EXIT
  a: do i=1,4
    b: do j=1,4
      if (i == 3 .and. j == 2) exit b  ! exit inner only
      if (i == 2 .and. j == 3) exit a  ! exit outer
      write(6, '(2i3)') i, j
    enddo b
  enddo a
end program test_exit_cycle_named
