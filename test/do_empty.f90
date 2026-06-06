! Empty DO loop body
program test_do_empty
  implicit none
  integer :: i, counter

  ! Empty DO loop (just increments counter)
  counter = 0
  do i=1,10
  enddo
  ! Counter should be unchanged - the loop body is empty
  write(6, '(a, i3)') 'counter:', counter

  ! Do-nothing loop
  do i=1,5
    ! intentionally empty
  enddo
  write(6, '(a, i3)') 'i after loop:', i

  ! Empty DO WHILE
  counter = 1
  i = 1
  do while(counter < 5)
    ! empty body - would be infinite if condition never changes!
    counter = counter + 1
  enddo
  write(6, '(a, i3)') 'final counter:', counter
end program test_do_empty
