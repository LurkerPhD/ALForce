! Native Fortran STREAM payload pack/unpack helpers mirroring
! openfast/modules/nwtc-library/src/ModReg.f90 (InitRegFile, RegPack,
! CloseRegFile, OpenRegFile, RegUnpack).
! Intentionally free procedures (no module) so EmitPass omits F2C_MIXED_BUILD
! when converting main.f90, matching OpenFAST's whole-project cpp_candidates
! build linked against native ModReg.f90.o.

subroutine pack_payload_and_close(u, tag1, val1, tag2, off_out)
  implicit none
  integer, intent(in) :: u
  integer(8), intent(in) :: tag1
  real(8), intent(in) :: val1
  integer(4), intent(in) :: tag2
  integer, intent(out) :: off_out
  integer(8) :: nptrs

  ! Mirror ModReg::InitRegFile -> RegPack -> CloseRegFile:
  ! query current stream POS, write placeholder count, write payload,
  ! patch count at POS=off_out, then close.
  inquire(unit=u, pos=off_out)
  nptrs = -1_8
  write(u) nptrs
  write(u) tag1
  write(u) val1
  write(u) tag2
  nptrs = 7_8
  write(u, pos=off_out) nptrs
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

subroutine write_full_stream_file(fname, a, b, t0, step, tag1, val1, tag2)
  implicit none
  character(*), intent(in) :: fname
  integer(4), intent(in) :: a, b, step, tag2
  real(8), intent(in) :: t0, val1
  integer(8), intent(in) :: tag1
  integer :: u, off_out

  u = 24
  open(unit=u, file=trim(fname), status='replace', form='unformatted', &
       access='stream', action='write')
  write(u) a
  write(u) b
  write(u) t0
  write(u) step
  call pack_payload_and_close(u, tag1, val1, tag2, off_out)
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
