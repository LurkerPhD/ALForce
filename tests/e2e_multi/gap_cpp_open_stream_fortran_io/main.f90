! gap_cpp_open_stream_fortran_io — source:
!   openfast/modules/nwtc-library/src/NWTC_IO.f90 (OpenBOutFile / OpenBInpFile)
!   + openfast/modules/openfast-library/src/FAST_Subs.f90 (FAST_CreateCheckpoint_T /
!     FAST_RestoreFromCheckpoint_T)
!   + native openfast/modules/nwtc-library/src/ModReg.f90 (InitRegFile / CloseRegFile /
!     OpenRegFile).
! Converted C++ opens an unformatted STREAM file and writes/reads header scalars;
! native Fortran continues writing/reading payload bytes on the same unit.
program main
  implicit none
  integer :: u, ios, ios2, fsize, off
  integer(4) :: a, b, step, a2, b2, step2, tag2
  integer(8) :: nptrs, tag1
  real(8) :: t0, t02, val1
  character(len=64) :: f1, f2

  f1 = 'gap_cpp_open_stream_fortran_io_1.bin'
  f2 = 'gap_cpp_open_stream_fortran_io_2.bin'

  call delete_file(22, f1)
  call delete_file(23, f2)

  ! Phase 1: C++ opens STREAM output (mirroring NWTC_IO::OpenBOutFile),
  ! C++ writes 4 header scalars (20 bytes), native Fortran queries POS=,
  ! writes 28-byte payload, patches count at POS=off, and closes.
  a = 4_4
  b = 1_4
  t0 = 0.0_8
  step = 300_4
  u = 22
  open(unit=u, file=trim(f1), status='unknown', form='unformatted', &
       access='stream', action='write', iostat=ios)
  write(u, iostat=ios) a
  write(u, iostat=ios) b
  write(u, iostat=ios) t0
  write(u, iostat=ios) step
  call pack_payload_and_close(u, 1_8, 5.0_8, 42_4, off)
  close(u)

  call query_file_size(f1, fsize)
  write(*, '(A,I0,1X,I0)') 'P1_OFF_SIZE=', off, fsize

  ! Phase 2: C++ opens Phase-1 STREAM file for input (mirroring NWTC_IO::OpenBInpFile),
  ! C++ reads 4 header scalars, native Fortran unpacks payload.
  a2 = -1_4; b2 = -1_4; t02 = -1.0_8; step2 = -1_4
  u = 23
  open(unit=u, file=trim(f1), status='old', form='unformatted', &
       access='stream', action='read', iostat=ios)
  read(u, iostat=ios) a2
  read(u, iostat=ios) b2
  read(u, iostat=ios) t02
  read(u, iostat=ios) step2
  call unpack_payload_and_close(u, nptrs, tag1, val1, tag2, ios2)
  close(u)
  write(*, '(A,I0,1X,I0,1X,L1,1X,I0)') 'P2_HDR=', a2, b2, (t02 == 0.0_8), step2
  write(*, '(A,I0,1X,I0,1X,I0,1X,L1,1X,I0)') 'P2_PAY=', ios2, nptrs, tag1, (val1 == 5.0_8), tag2

  ! Phase 3: Native Fortran writes a valid 48-byte STREAM file; C++ opens it
  ! for input, reads 4 header scalars, and native Fortran unpacks payload
  ! (isolates C++-opened STREAM read handoff to native Fortran).
  call write_full_stream_file(f2, 4_4, 1_4, 2.0_8, 300_4, 1_8, 5.0_8, 99_4)
  a2 = -1_4; b2 = -1_4; t02 = -1.0_8; step2 = -1_4
  u = 23
  open(unit=u, file=trim(f2), status='old', form='unformatted', &
       access='stream', action='read', iostat=ios)
  read(u, iostat=ios) a2
  read(u, iostat=ios) b2
  read(u, iostat=ios) t02
  read(u, iostat=ios) step2
  call unpack_payload_and_close(u, nptrs, tag1, val1, tag2, ios2)
  close(u)
  write(*, '(A,I0,1X,I0,1X,L1,1X,I0)') 'P3_HDR=', a2, b2, (t02 == 2.0_8), step2
  write(*, '(A,I0,1X,I0,1X,I0,1X,L1,1X,I0)') 'P3_PAY=', ios2, nptrs, tag1, (val1 == 5.0_8), tag2

  call delete_file(22, f1)
  call delete_file(23, f2)
end program main
