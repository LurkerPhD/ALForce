program driver
  implicit none
  integer, parameter :: u = 31
  integer :: ios, ios1, ios2, ios_eof
  character(len=32) :: line1, line2

  open(unit=u, file='gap_adopted_fmt_read_iostat.txt', status='replace', action='write', iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', 'OPEN_WRITE_FAIL ', ios
    stop 1
  end if
  write(u, '(A)') 'first'
  write(u, '(A)') 'second'
  close(u)

  open(unit=u, file='gap_adopted_fmt_read_iostat.txt', status='old', action='read', iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', 'OPEN_READ_FAIL ', ios
    stop 2
  end if

  call read_lines(u, line1, ios1, line2, ios2, ios_eof)
  close(u, status='delete')

  print '(A,I0,A,A)', 'L1 IOS=', ios1, ' VAL=', trim(line1)
  print '(A,I0,A,A)', 'L2 IOS=', ios2, ' VAL=', trim(line2)
  if (ios_eof < 0) then
    print '(A)', 'EOF_NEG=T'
  else
    print '(A,I0)', 'EOF_NEG=F IOS=', ios_eof
  end if
end program driver
