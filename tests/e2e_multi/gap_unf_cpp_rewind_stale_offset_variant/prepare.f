c     Mimics MYSTRAN LINK0/BD_SLOAD/LINK1 for the L1W scratch file
c     (identical to the parent gap_unf_cpp_rewind_stale_offset):
c       (1) FILE_OPEN(L1W,'WRITE_STIME') writes an STIME record first
c           (record 1), then BD_SLOAD writes (SETID,SPOINT,FMAG) data
c           records (record 2...).
c       (2) LINK1 reopens L1W with FILE_OPEN(L1W,'READ_STIME'), which
c           consumes the STIME record, so SLOAD_PROC reads begin at
c           record 2 (the first data record).
c     The file is exactly 12 + 24 = 36 bytes: record 1 (STIME) ends at
c     byte 12, record 2 (data) ends at byte 36 == EOF.
c     Unit 10 stays OPEN on return: the converted/fortran SLOAD_READ
c     continues on the SAME connection, and the native read_after_rewind
c     must resume on it too — no reopen is allowed in this variant.
      subroutine prepare
      implicit none
      integer, parameter :: L1W = 10
      integer :: stime, setid, spoint
      real(8) :: fmag
      stime = 825110618
      open(L1W, file='gap_unf_cpp_rewind_stale_offset_variant.dat',
     &     status='replace', form='unformatted')
      write(L1W) stime
      write(L1W) 1, 2, 765.4d0
      close(L1W)
      open(L1W, file='gap_unf_cpp_rewind_stale_offset_variant.dat',
     &     status='old', form='unformatted', position='rewind')
      read(L1W) stime
      end
