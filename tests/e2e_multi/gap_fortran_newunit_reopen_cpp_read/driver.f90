program driver
  implicit none
  integer :: u, ngrid1, nshells1, ngrid2, nshells2, ios
  real(8) :: dr1, dr2

  open(newunit=u, file='gap_newunit_reopen_a.txt', status='replace', action='write', iostat=ios)
  if (ios /= 0) stop 1
  write(u, '(A)') '0.02, 500,2'
  write(u, '(A)') '0.05, 999,9'
  close(u)

  open(newunit=u, file='gap_newunit_reopen_b.txt', status='replace', action='write', iostat=ios)
  if (ios /= 0) stop 2
  write(u, '(A)') '0.02, 500,1'
  write(u, '(A)') '0.08, 888,8'
  close(u)

  open(newunit=u, file='gap_newunit_reopen_a.txt', status='old', action='read', iostat=ios)
  if (ios /= 0) stop 3
  call read_sk_header(u, dr1, ngrid1, nshells1)
  close(u, status='delete')

  open(newunit=u, file='gap_newunit_reopen_b.txt', status='old', action='read', iostat=ios)
  if (ios /= 0) stop 4
  call read_sk_header(u, dr2, ngrid2, nshells2)
  close(u, status='delete')

  print '(A,F4.2,1X,I0,1X,I0)', 'CALL1: ', dr1, ngrid1, nshells1
  print '(A,F4.2,1X,I0,1X,I0)', 'CALL2: ', dr2, ngrid2, nshells2
  if (ngrid1 == 500 .and. nshells1 == 2 .and. ngrid2 == 500 .and. nshells2 == 1) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
  end if
end program driver
