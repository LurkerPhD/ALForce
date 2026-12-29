! ------------------------------------------------------------------------
! W2-M2 / W3 gaps (#2, #3): Non-advancing READ state transitions.
!   Case 1: nonadv READ -> REWIND -> nonadv READ must clear nonadv_pending
!           (native: AB AB; current runtime: AB CD).
!   Case 2: nonadv READ -> BACKSPACE -> nonadv READ must clear nonadv_pending
!           (native: AB AB; current runtime: AB CD).
!   Case 3: nonadv READ -> advancing READ -> nonadv READ must finish the
!           current record and clear nonadv_pending
!           (native: AB CD 12; current runtime: AB 12 CD).
!   Case 4: nonadv READ -> OPEN(POSITION='APPEND') -> WRITE -> REWIND ->
!           nonadv READ must clear nonadv_pending and append cleanly.
! ------------------------------------------------------------------------
program gap_nonadv_read_reposition_and_advance
  implicit none
  integer :: u, ios
  character(len=2) :: s1, s2, s3
  character(len=16) :: line

  ! Case 1: nonadv READ -> REWIND -> nonadv READ
  u = 41
  open(u, status='scratch', form='formatted', access='sequential')
  write(u, '(A)') 'ABCDEF'
  write(u, '(A)') '123456'
  rewind(u)
  s1 = ''; s2 = ''
  read(u, '(A2)', advance='no', iostat=ios) s1
  rewind(u)
  read(u, '(A2)', advance='no', iostat=ios) s2
  close(u)
  write(*, '(A,A,1X,A)') 'C1: ', s1, s2

  ! Case 2: nonadv READ -> BACKSPACE -> nonadv READ
  u = 42
  open(u, status='scratch', form='formatted', access='sequential')
  write(u, '(A)') 'ABCDEF'
  write(u, '(A)') '123456'
  rewind(u)
  s1 = ''; s2 = ''
  read(u, '(A2)', advance='no', iostat=ios) s1
  backspace(u)
  read(u, '(A2)', advance='no', iostat=ios) s2
  close(u)
  write(*, '(A,A,1X,A)') 'C2: ', s1, s2

  ! Case 3: nonadv READ -> advancing READ -> nonadv READ
  u = 43
  open(u, status='scratch', form='formatted', access='sequential')
  write(u, '(A)') 'ABCDEF'
  write(u, '(A)') '123456'
  rewind(u)
  s1 = ''; s2 = ''; s3 = ''
  read(u, '(A2)', advance='no', iostat=ios) s1
  read(u, '(A2)', iostat=ios) s2
  read(u, '(A2)', advance='no', iostat=ios) s3
  close(u)
  write(*, '(A,A,1X,A,1X,A)') 'C3: ', s1, s2, s3

  ! Case 4: nonadv READ -> CLOSE -> OPEN(POSITION='APPEND') -> WRITE -> REWIND -> READ
  u = 44
  open(u, file='gap_nonadv_append.tmp', status='replace', &
       form='formatted', access='sequential')
  write(u, '(A)') 'ABCDEF'
  rewind(u)
  s1 = ''
  read(u, '(A2)', advance='no', iostat=ios) s1
  close(u, status='keep')
  open(u, file='gap_nonadv_append.tmp', status='old', position='append', iostat=ios)
  write(u, '(A)') 'XYZ'
  rewind(u)
  s2 = ''
  read(u, '(A2)', advance='no', iostat=ios) s2
  line = ''
  read(u, '(A)', iostat=ios) line
  write(*, '(A,A,1X,A,1X,A)') 'C4A: ', s1, s2, trim(line)
  line = ''
  read(u, '(A)', iostat=ios) line
  write(*, '(A,A)') 'C4B: ', trim(line)
  close(u, status='delete')
end program gap_nonadv_read_reposition_and_advance
