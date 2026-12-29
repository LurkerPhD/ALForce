! ------------------------------------------------------------------------
! W2-M2 / W3 gaps (#4): ENDFILE and ADVANCE='NO' WRITE reposition state.
!   Case 1: Fast-path formatted WRITEs -> ENDFILE -> REWIND -> READ +
!           overwrite must invalidate fmt_append_pos/seq_trunc_end.
!   Case 2: ADVANCE='NO' WRITE -> REWIND -> READ -> CLOSE must finalize
!           the open record without emitting a spurious blank line.
!   Case 3: WRITE + ADVANCE='NO' WRITE -> BACKSPACE -> READ must finalize
!           the open record and position at the start of that record.
!   Case 4: ADVANCE='NO' WRITE -> ENDFILE -> REWIND -> READ must preserve
!           the open record before truncating.
! ------------------------------------------------------------------------
program gap_endfile_and_nonadv_write_reposition
  implicit none
  integer :: u, ios, n
  character(len=20) :: line

  ! Case 1: Fast-path WRITE -> REWIND -> READ 1 -> ENDFILE -> REWIND -> READ all
  u = 51
  open(u, status='scratch', form='formatted', access='sequential')
  write(u, '(A)') 'LINE1'
  write(u, '(A)') 'LINE2'
  write(u, '(A)') 'LINE3'
  rewind(u)
  read(u, '(A)', iostat=ios) line
  endfile(u)
  rewind(u)
  n = 0
  do
    line = ''
    read(u, '(A)', iostat=ios) line
    if (ios /= 0) exit
    n = n + 1
    write(*, '(A,I0,1X,A)') 'C1_', n, trim(line)
  end do
  write(*, '(A,I0)') 'C1_N=', n
  close(u)

  ! Case 2: ADVANCE='NO' WRITE -> REWIND -> READ -> CLOSE
  u = 52
  open(u, file='gap_nonadv_wr_rew.tmp', status='replace', &
       form='formatted', access='sequential')
  write(u, '(A)', advance='no') 'HELLO'
  rewind(u)
  line = ''
  read(u, '(A)', iostat=ios) line
  write(*, '(A,I0,1X,A)') 'C2_R: ', ios, trim(line)
  close(u, status='keep')

  open(u, file='gap_nonadv_wr_rew.tmp', status='old', &
       form='formatted', access='sequential')
  n = 0
  do
    line = ''
    read(u, '(A)', iostat=ios) line
    if (ios /= 0) exit
    n = n + 1
    write(*, '(A,I0,1X,A)') 'C2_REOPEN_', n, trim(line)
  end do
  write(*, '(A,I0)') 'C2_N=', n
  close(u, status='delete')

  ! Case 3: WRITE + ADVANCE='NO' WRITE -> BACKSPACE -> READ
  u = 53
  open(u, status='scratch', form='formatted', access='sequential')
  write(u, '(A)') 'LINE1'
  write(u, '(A)', advance='no') 'HELLO'
  backspace(u)
  line = ''
  read(u, '(A)', iostat=ios) line
  write(*, '(A,I0,1X,A)') 'C3_1: ', ios, trim(line)
  line = ''
  read(u, '(A)', iostat=ios) line
  write(*, '(A,L1)') 'C3_2_EOF=', (ios < 0)
  close(u)

  ! Case 4: ADVANCE='NO' WRITE -> ENDFILE -> REWIND -> READ
  u = 54
  open(u, status='scratch', form='formatted', access='sequential')
  write(u, '(A)', advance='no') 'HELLO'
  endfile(u)
  rewind(u)
  line = ''
  read(u, '(A)', iostat=ios) line
  write(*, '(A,I0,1X,A)') 'C4_1: ', ios, trim(line)
  read(u, '(A)', iostat=ios) line
  write(*, '(A,L1)') 'C4_2_EOF=', (ios < 0)
  close(u)
end program gap_endfile_and_nonadv_write_reposition
