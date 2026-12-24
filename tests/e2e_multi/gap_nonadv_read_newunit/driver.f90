program driver
  implicit none
  integer :: wunit, runit, ios, nread
  character(len=16) :: buf
  character(len=:), allocatable :: line
  logical :: ok

  open(newunit=wunit, file='gap_nonadv_newunit_data.txt', status='replace', action='write', iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', 'OPEN_WRITE_FAIL ', ios
    stop 1
  end if
  write(wunit, '(A)') 'hello'
  close(wunit)

  open(newunit=runit, file='gap_nonadv_newunit_data.txt', status='old', action='read', &
       form='formatted', access='stream', iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', 'OPEN_READ_FAIL ', ios
    stop 2
  end if

  call read_line_nonadv(runit, buf, nread, ios)
  close(runit, status='delete')

  if (nread > 0) then
    line = buf(1:nread)
  else
    line = '<EMPTY>'
  end if

  ok = (runit < 0) .and. (nread == 5) .and. is_iostat_eor(ios) .and. (line == 'hello')
  print '(A,L1)', 'NEG_UNIT=', (runit < 0)
  print '(A,I0)', 'NREAD=', nread
  print '(A,L1)', 'IS_EOR=', is_iostat_eor(ios)
  print '(A,A)', 'LINE=', line
  if (ok) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
  end if
end program driver
