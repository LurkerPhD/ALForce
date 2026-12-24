program driver
  implicit none
  integer :: wunit, runit, ios
  real(8) :: vals(2, 2)

  open(newunit=wunit, file='gap_newunit_data.txt', status='replace', action='write', iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', 'OPEN_WRITE_FAIL ', ios
    stop 1
  end if
  write(wunit, '(A)') '1.5 2.5'
  write(wunit, '(A)') '3.5 4.5'
  close(wunit)

  open(newunit=runit, file='gap_newunit_data.txt', status='old', action='read', iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', 'OPEN_READ_FAIL ', ios
    stop 2
  end if

  call read_matrix(runit, vals, ios)
  close(runit, status='delete')

  print '(A,I0)', 'IOS=', ios
  print '(4F6.1)', vals(1, 1), vals(2, 1), vals(1, 2), vals(2, 2)
end program driver
