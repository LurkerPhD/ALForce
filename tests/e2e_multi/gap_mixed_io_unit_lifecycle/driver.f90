! Native Fortran driver exercising mixed-build I/O lifecycle transitions.
program gap_mixed_io_unit_lifecycle
  implicit none
  integer :: u, ios, ios1, ios2, v1, v2, v3
  logical :: op
  character(len=32) :: line
  character(len=*), parameter :: f_recreate = 'gap_ml_recreate.dat'
  character(len=*), parameter :: f_close_new = 'gap_ml_close_new.dat'
  character(len=*), parameter :: f_keep = 'gap_ml_keep_dup.dat'
  character(len=*), parameter :: f_bs = 'gap_ml_bs.dat'
  character(len=*), parameter :: f_rw = 'gap_ml_rw.dat'

  ! 1. Delete + recreate same filename + NEWUNIT reopen
  open(newunit=u, file=f_recreate, status='REPLACE', form='FORMATTED')
  write(u, '(A)') 'OLD_1'
  write(u, '(A)') 'OLD_2'
  close(u)
  open(newunit=u, file=f_recreate, status='OLD', form='FORMATTED', action='READ')
  call cpp_read_line(u, line, ios)
  write(*, '(A,I0,1X,A)') 'REC1:', ios, trim(line)
  close(u, status='DELETE')

  open(newunit=u, file=f_recreate, status='REPLACE', form='FORMATTED')
  write(u, '(A)') 'NEW_1'
  write(u, '(A)') 'NEW_2'
  close(u)
  open(newunit=u, file=f_recreate, status='OLD', form='FORMATTED', action='READ')
  call cpp_read_line(u, line, ios)
  write(*, '(A,I0,1X,A)') 'REC2:', ios, trim(line)
  close(u, status='DELETE')

  ! 2. C++ CLOSE(newunit, STATUS='DELETE', IOSTAT=ios) before any C++ I/O
  open(newunit=u, file=f_close_new, status='REPLACE', form='FORMATTED')
  write(u, '(A)') 'TMP'
  call cpp_close_unit_del(u, ios)
  inquire(unit=u, opened=op)
  write(*, '(A,I0,1X,L1)') 'CLOSE_NEW:', ios, op

  ! 3. Duplicate CLOSE(pos_unit, STATUS='DELETE', IOSTAT=ios) after KEEP
  call cpp_write_keep_then_dup_del(41, f_keep, ios1, ios2)
  open(newunit=u, file=f_keep, status='OLD', form='FORMATTED', action='READ')
  read(u, '(A)') line
  close(u, status='DELETE')
  write(*, '(A,I0,1X,I0,1X,A)') 'DUP_CLOSE:', ios1, ios2, trim(line)

  ! 4. Interleaved Fortran/C++ READ + BACKSPACE + READ on NEWUNIT
  open(newunit=u, file=f_bs, status='REPLACE', form='FORMATTED')
  write(u, '(A)') 'L1'
  write(u, '(A)') 'L2'
  write(u, '(A)') 'L3'
  close(u)
  open(newunit=u, file=f_bs, status='OLD', form='FORMATTED', action='READ')
  read(u, '(A)') line
  write(*, '(A,A)') 'BS1:', trim(line)
  call cpp_read_line(u, line, ios)
  write(*, '(A,I0,1X,A)') 'BS2:', ios, trim(line)
  call cpp_backspace_unit(u, ios)
  write(*, '(A,I0)') 'BS_STAT:', ios
  read(u, '(A)') line
  write(*, '(A,A)') 'BS3:', trim(line)
  call cpp_read_line(u, line, ios)
  write(*, '(A,I0,1X,A)') 'BS4:', ios, trim(line)
  close(u, status='DELETE')

  ! 5. Interleaved Fortran/C++ WRITE + REWIND + READ on C++-opened unit 42
  call cpp_open_rw_unit(42, f_rw)
  call cpp_write_int(42, 10)
  write(42, '(I0)') 20
  call cpp_write_int(42, 30)
  call cpp_rewind_unit(42, ios)
  read(42, *) v1
  call cpp_read_int(42, v2, ios)
  read(42, *) v3
  call cpp_close_unit_del(42, ios)
  write(*, '(A,3(I0,1X),I0)') 'RW:', v1, v2, v3, ios
  write(*, '(A)') 'PASS'
end program gap_mixed_io_unit_lifecycle
