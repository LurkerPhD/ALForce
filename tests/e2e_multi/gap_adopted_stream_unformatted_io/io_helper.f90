! Native Fortran stream I/O helper (mirrors NWTC_IO::OpenBOutFile/OpenBInpFile
! and ModReg::InitRegFile/CloseRegFile/OpenRegFile).
! Intentionally not inside a module so has_native_external_modules stays false.

subroutine open_stream_out(u, fname)
  implicit none
  integer, intent(out) :: u
  character(*), intent(in) :: fname

  u = 23
  open(unit=u, file=trim(fname), status='replace', form='unformatted', &
       access='stream', action='write')
end subroutine open_stream_out

subroutine open_stream_in(u, fname)
  implicit none
  integer, intent(out) :: u
  character(*), intent(in) :: fname

  u = 23
  open(unit=u, file=trim(fname), status='old', form='unformatted', &
       access='stream', action='read')
end subroutine open_stream_in

subroutine pack_payload_and_close(u, tag1, val1, tag2)
  implicit none
  integer, intent(in) :: u
  integer(8), intent(in) :: tag1
  real(8), intent(in) :: val1
  integer(4), intent(in) :: tag2
  integer(8) :: nptrs
  integer :: off

  ! Mirror ModReg::InitRegFile -> Pack -> CloseRegFile:
  ! query current stream POS, write placeholder count, write payload,
  ! patch count at POS=off, then close.
  inquire(unit=u, pos=off)
  nptrs = 0_8
  write(u) nptrs
  write(u) tag1
  write(u) val1
  write(u) tag2
  nptrs = 7_8
  write(u, pos=off) nptrs
  close(u)
end subroutine pack_payload_and_close

subroutine unpack_payload_and_close(u, nptrs, tag1, val1, tag2, ios)
  implicit none
  integer, intent(in) :: u
  integer(8), intent(out) :: nptrs, tag1
  real(8), intent(out) :: val1
  integer(4), intent(out) :: tag2
  integer, intent(out) :: ios

  nptrs = -1_8
  tag1 = -1_8
  val1 = -1.0_8
  tag2 = -1_4

  read(u, iostat=ios) nptrs
  if (ios == 0) read(u, iostat=ios) tag1
  if (ios == 0) read(u, iostat=ios) val1
  if (ios == 0) read(u, iostat=ios) tag2
  close(u)
end subroutine unpack_payload_and_close

subroutine write_full_stream_file(u, fname, a, b, t0, step, tag1, val1, tag2)
  implicit none
  integer, intent(out) :: u
  character(*), intent(in) :: fname
  integer(4), intent(in) :: a, b, step, tag2
  real(8), intent(in) :: t0, val1
  integer(8), intent(in) :: tag1

  call open_stream_out(u, fname)
  write(u) a
  write(u) b
  write(u) t0
  write(u) step
  call pack_payload_and_close(u, tag1, val1, tag2)
end subroutine write_full_stream_file

subroutine query_file_size(fname, fsize)
  implicit none
  character(*), intent(in) :: fname
  integer, intent(out) :: fsize

  inquire(file=trim(fname), size=fsize)
end subroutine query_file_size

subroutine delete_file(u, fname)
  implicit none
  integer, intent(in) :: u
  character(*), intent(in) :: fname
  integer :: ios

  open(unit=u, file=trim(fname), status='old', iostat=ios)
  if (ios == 0) close(u, status='delete')
end subroutine delete_file
