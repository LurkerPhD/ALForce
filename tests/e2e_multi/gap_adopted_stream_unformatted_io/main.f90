! gap_adopted_stream_unformatted_io — source: openfast/modules/openfast-library/src/FAST_Subs.f90
! (FAST_CreateCheckpoint_T + FAST_RestoreFromCheckpoint_T).
! Native Fortran opens an unformatted STREAM file; converted C++ writes/reads
! header scalars on that adopted unit, then native Fortran writes/reads the
! payload on the same unit.
program main
  implicit none
  integer :: u, ios, ios2, fsize
  integer(4) :: a, b, step, a2, b2, step2, tag2
  integer(8) :: nptrs, tag1
  real(8) :: t0, t02, val1
  character(len=64) :: f1, f2

  f1 = 'gap_adopted_stream_unformatted_io_1.bin'
  f2 = 'gap_adopted_stream_unformatted_io_2.bin'

  ! Phase 1: Fortran opens STREAM output, C++ writes 4 header scalars (20 bytes),
  ! Fortran writes payload (28 bytes) and closes, then C++ closes unit.
  a = 4_4
  b = 1_4
  t0 = 0.0_8
  step = 300_4
  call open_stream_out(u, f1)
  write(u, iostat=ios) a
  write(u, iostat=ios) b
  write(u, iostat=ios) t0
  write(u, iostat=ios) step
  call pack_payload_and_close(u, 1_8, 5.0_8, 42_4)
  close(u)

  call query_file_size(f1, fsize)
  write(*, '(A,I0)') 'P1_SIZE=', fsize

  ! Phase 2: Fortran opens Phase-1 STREAM file for input, C++ reads 4 header
  ! scalars, Fortran unpacks payload.
  a2 = -1_4; b2 = -1_4; t02 = -1.0_8; step2 = -1_4
  call open_stream_in(u, f1)
  read(u, iostat=ios) a2
  read(u, iostat=ios) b2
  read(u, iostat=ios) t02
  read(u, iostat=ios) step2
  call unpack_payload_and_close(u, nptrs, tag1, val1, tag2, ios2)
  close(u)
  write(*, '(A,I0,1X,I0,1X,L1,1X,I0)') 'P2_HDR=', a2, b2, (t02 == 0.0_8), step2
  write(*, '(A,I0,1X,I0,1X,I0,1X,L1,1X,I0)') 'P2_PAY=', ios2, nptrs, tag1, (val1 == 5.0_8), tag2

  ! Phase 3: Pure-Fortran writes valid 48-byte STREAM file; Fortran opens it
  ! for input, C++ reads 4 header scalars, Fortran unpacks payload (isolates
  ! adopted STREAM read + position handoff to Fortran).
  call write_full_stream_file(u, f2, 4_4, 1_4, 2.0_8, 300_4, 1_8, 5.0_8, 99_4)
  a2 = -1_4; b2 = -1_4; t02 = -1.0_8; step2 = -1_4
  call open_stream_in(u, f2)
  read(u, iostat=ios) a2
  read(u, iostat=ios) b2
  read(u, iostat=ios) t02
  read(u, iostat=ios) step2
  call unpack_payload_and_close(u, nptrs, tag1, val1, tag2, ios2)
  close(u)
  write(*, '(A,I0,1X,I0,1X,L1,1X,I0)') 'P3_HDR=', a2, b2, (t02 == 2.0_8), step2
  write(*, '(A,I0,1X,I0,1X,I0,1X,L1,1X,I0)') 'P3_PAY=', ios2, nptrs, tag1, (val1 == 5.0_8), tag2

  call delete_file(u, f1)
  call delete_file(u, f2)
end program main
