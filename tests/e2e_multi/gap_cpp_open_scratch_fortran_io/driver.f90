program driver
  implicit none
  integer :: iu, n, s, stat

  open(newunit=iu, status='scratch')

  call write_vals(iu, 11, 22, stat)
  if (stat /= 0) then
    print '(a,i0)', 'WRITE_ERR = ', stat
    error stop 1
  end if

  rewind(iu)

  call read_vals(iu, n, s, stat)
  if (stat /= 0) then
    print '(a,i0)', 'READ_ERR = ', stat
    error stop 1
  end if

  close(iu)

  print '(a,i0)', 'COUNT = ', n
  print '(a,i0)', 'SUM = ', s
  if (n /= 2 .or. s /= 33) then
    print '(a)', 'FAIL'
    error stop 1
  end if
  print '(a)', 'PASS'
end program driver
