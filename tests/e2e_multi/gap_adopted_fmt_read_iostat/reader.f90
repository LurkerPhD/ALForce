subroutine read_lines(u, line1, ios1, line2, ios2, ios_eof)
  implicit none
  integer, intent(in) :: u
  character(len=32), intent(out) :: line1, line2
  integer, intent(out) :: ios1, ios2, ios_eof
  character(len=32) :: line3

  line1 = ''
  line2 = ''
  line3 = ''

  ! Simulate stale IOSTAT=-1 left over from a prior EOF read
  ios1 = -1
  read(u, '(A)', iostat=ios1) line1

  ! Normal read with IOSTAT=0
  ios2 = 0
  read(u, '(A)', iostat=ios2) line2

  ! EOF read starting from IOSTAT=0 must report negative status
  ios_eof = 0
  read(u, '(A)', iostat=ios_eof) line3
end subroutine read_lines
