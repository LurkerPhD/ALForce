subroutine append_tag(fname, msg)
  implicit none
  character(len=*), intent(in) :: fname
  character(len=*), intent(in) :: msg
  integer :: fd

  open(newunit=fd, file=fname, position='append')
  call fort_write_line(fd, msg)
  close(fd)
end subroutine append_tag
