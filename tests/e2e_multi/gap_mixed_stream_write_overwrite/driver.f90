program driver
  use native_reader_mod, only : read_first_byte
  implicit none
  character(len=*), parameter :: filename = 'gap_mixed_stream_write_overwrite.bin'
  character(len=*), parameter :: header = &
    char(int(z'93')) // 'NUMPY' // char(1) // char(0)
  integer :: io, first_byte, payload(4)

  payload = [7832, 7656, 7482, 7310]

  open(newunit=io, file=filename, form='unformatted', access='stream')
  write(io) header
  write(io) payload
  close(io)

  call read_first_byte(filename, first_byte)
  if (first_byte /= int(z'93')) then
    print '(a,i0)', 'BAD_FIRST_BYTE = ', first_byte
    error stop 1
  end if

  print '(a)', 'PASS'
end program driver
