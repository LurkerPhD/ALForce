! Non-advancing I/O (ADVANCE='NO')
program test_non_advancing_io
  implicit none
  integer :: i

  ! Write without newline
  do i=1,5
    write(6, '(i2, 1x)', advance='no') i
  enddo
  write(6, *) ''  ! final newline

  ! Write a prompt without newline
  write(6, '(a)', advance='no') 'Processing'
  do i=1,3
    write(6, '(a)', advance='no') '.'
  enddo
  write(6, '(a)') 'done'

  ! Using non-advancing with format
  write(6, '(a)', advance='no') 'Value: '
  write(6, '(f5.2)') 3.14
end program test_non_advancing_io
