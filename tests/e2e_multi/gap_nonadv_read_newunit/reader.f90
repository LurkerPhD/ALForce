subroutine read_line_nonadv(u, buf, nread, ios)
  implicit none
  integer, intent(in) :: u
  character(len=*), intent(out) :: buf
  integer, intent(out) :: nread
  integer, intent(out) :: ios

  buf = ''
  nread = -99
  ios = 0
  read(u, '(a)', advance='no', iostat=ios, size=nread) buf
end subroutine read_line_nonadv
