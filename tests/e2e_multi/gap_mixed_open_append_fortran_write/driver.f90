program driver
  implicit none
  character(len=*), parameter :: fname = 'gap_mixed_open_append_fortran_write.dat'
  character(len=32) :: line1, line2, buf
  integer :: fd, ios, n

  open(newunit=fd, file=fname, status='replace', form='formatted', access='sequential')
  close(fd)

  call append_tag(fname, 'FIRST_RECORD')
  call append_tag(fname, 'SECOND')

  line1 = ''
  line2 = ''
  n = 0
  open(newunit=fd, file=fname, status='old', form='formatted', access='sequential')
  do
    read(fd, '(A)', iostat=ios) buf
    if (ios /= 0) exit
    n = n + 1
    if (n == 1) line1 = buf
    if (n == 2) line2 = buf
  end do
  close(fd, status='delete')

  print '(A,I0)', 'nlines=', n
  print '(A,A)', 'line1=', trim(line1)
  print '(A,A)', 'line2=', trim(line2)
  if (n == 2 .and. trim(line1) == 'FIRST_RECORD' .and. trim(line2) == 'SECOND') then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
  end if
end program driver
