subroutine fort_write_line(fd, msg)
  implicit none
  integer, intent(in) :: fd
  character(len=*), intent(in) :: msg

  write(fd, '(A)') trim(msg)
end subroutine fort_write_line
