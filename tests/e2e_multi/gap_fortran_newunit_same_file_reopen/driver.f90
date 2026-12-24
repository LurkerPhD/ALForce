program driver
  implicit none
  integer :: u1, u2, u3, ios
  integer :: ngrid1, nshells1, ngrid2, nshells2, ngrid3, nshells3, ngrid4, nshells4
  real(8) :: dr1, dr2, dr3, dr4

  open(newunit=u1, file='gap_newunit_same.txt', status='replace', action='write', iostat=ios)
  if (ios /= 0) stop 1
  write(u1, '(A)') '0.02, 500,2'
  write(u1, '(A)') '0.05, 999,9'
  close(u1)

  ! Open once and perform two consecutive reads (must advance, never rewind).
  open(newunit=u1, file='gap_newunit_same.txt', status='old', action='read', iostat=ios)
  if (ios /= 0) stop 2
  call read_sk_header(u1, dr1, ngrid1, nshells1)
  call read_sk_header(u1, dr2, ngrid2, nshells2)
  close(u1)

  ! Reopen the SAME path (likely reusing the same NEWUNIT number).
  open(newunit=u2, file='gap_newunit_same.txt', status='old', action='read', iostat=ios)
  if (ios /= 0) stop 3
  call read_sk_header(u2, dr3, ngrid3, nshells3)
  close(u2, status='delete')

  ! Recreate the SAME path with different contents (likely reusing NEWUNIT).
  open(newunit=u3, file='gap_newunit_same.txt', status='replace', action='write', iostat=ios)
  if (ios /= 0) stop 4
  write(u3, '(A)') '0.77, 123,4'
  close(u3)

  open(newunit=u3, file='gap_newunit_same.txt', status='old', action='read', iostat=ios)
  if (ios /= 0) stop 5
  call read_sk_header(u3, dr4, ngrid4, nshells4)
  close(u3, status='delete')

  print '(A,L1)', 'REUSED_SAME: ', (u2 == u1)
  print '(A,L1)', 'REUSED_RECREATE: ', (u3 == u1)
  print '(A,F4.2,1X,I0,1X,I0)', 'READ1: ', dr1, ngrid1, nshells1
  print '(A,F4.2,1X,I0,1X,I0)', 'READ2: ', dr2, ngrid2, nshells2
  print '(A,F4.2,1X,I0,1X,I0)', 'REOPEN: ', dr3, ngrid3, nshells3
  print '(A,F4.2,1X,I0,1X,I0)', 'RECREATE: ', dr4, ngrid4, nshells4
  if (ngrid1 == 500 .and. nshells1 == 2 .and. &
      ngrid2 == 999 .and. nshells2 == 9 .and. &
      ngrid3 == 500 .and. nshells3 == 2 .and. &
      ngrid4 == 123 .and. nshells4 == 4) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
  end if
end program driver
