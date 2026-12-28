subroutine open_out_file(u, fname)
  implicit none
  integer, intent(out) :: u
  character(*), intent(in) :: fname

  u = 22
  open(unit=u, file=trim(fname), status='replace', action='write', form='formatted')
end subroutine open_out_file

subroutine open_newunit_file(u, fname)
  implicit none
  integer, intent(out) :: u
  character(*), intent(in) :: fname

  open(newunit=u, file=trim(fname), status='replace', action='write', form='formatted')
end subroutine open_newunit_file

subroutine wr_file_nr(u, str)
  implicit none
  integer, intent(in) :: u
  character(*), intent(in) :: str

  write(u, '(A)', advance='no') str
end subroutine wr_file_nr

subroutine close_and_dump_file(u, fname, prefix)
  implicit none
  integer, intent(in) :: u
  character(*), intent(in) :: fname, prefix
  integer :: ru, ios, n
  character(len=256) :: line

  close(u)
  open(newunit=ru, file=trim(fname), status='old', action='read', form='formatted')
  n = 0
  do
    read(ru, '(A)', iostat=ios) line
    if (ios /= 0) exit
    n = n + 1
    write(*, '(A,I0,A,A)') trim(prefix), n, ':', trim(line)
    if (n >= 30) exit
  end do
  close(ru, status='delete')
  write(*, '(A,A,I0)') trim(prefix), 'LINES=', n
end subroutine close_and_dump_file
