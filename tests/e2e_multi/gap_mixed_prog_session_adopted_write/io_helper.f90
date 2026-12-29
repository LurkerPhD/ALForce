! Native Fortran file I/O helper (mirrors NWTC_IO::OpenFOutFile + WrFileNR).
! Intentionally not inside a module so has_native_external_modules stays false.
subroutine open_out_file(u)
  implicit none
  integer, intent(out) :: u

  u = 21
  open(unit=u, file='gap_mixed_prog_session_adopted_write.out', &
       status='replace', action='write', form='formatted')
end subroutine open_out_file

subroutine wr_file_nr(u, str)
  implicit none
  integer, intent(in) :: u
  character(*), intent(in) :: str

  write(u, '(A)', advance='no') str
end subroutine wr_file_nr

subroutine close_and_dump_out_file(u)
  implicit none
  integer, intent(in) :: u
  integer :: ios, n
  character(len=256) :: line

  close(u)
  open(unit=u, file='gap_mixed_prog_session_adopted_write.out', &
       status='old', action='read', form='formatted')
  n = 0
  do
    read(u, '(A)', iostat=ios) line
    if (ios /= 0) exit
    n = n + 1
    write(*, '(A,I0,A,A)') 'L', n, ':', trim(line)
    if (n >= 30) exit
  end do
  close(u, status='delete')
  write(*, '(A,I0)') 'LINES=', n
end subroutine close_and_dump_out_file
