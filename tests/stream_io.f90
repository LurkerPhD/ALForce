! STREAM I/O (ACCESS='STREAM')
program test_stream_io
  implicit none
  integer :: values(5), read_vals(5)
  character(len=80) :: fname
  integer :: i

  fname = 'fable_tmp_stream_test'
  ! Initialize values individually (no array constructor yet)
  values(1) = 10
  values(2) = 20
  values(3) = 30
  values(4) = 40
  values(5) = 50

  ! Write binary stream
  open(1, file=fname, access='stream', form='unformatted', status='replace')
  write(1) values
  close(1)

  ! Read binary stream
  read_vals = 0
  open(1, file=fname, access='stream', form='unformatted', status='old')
  read(1) read_vals
  close(1)

  write(6, '(5i4)') read_vals

  ! Stream with POS= (positioning)
  open(1, file=fname, access='stream', form='unformatted', status='old')
  ! Read from position 5 (1-based in Fortran)
  read(1, pos=5) read_vals(2)
  close(1)
  write(6, '(i4)') read_vals(2)
end program test_stream_io
