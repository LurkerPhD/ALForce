c     Mimics MYSTRAN L1F setup: write STIME + RTYPE + data records, then
c     reopen with READ_STIME (native Fortran consumes the 4-byte STIME
c     record, leaving the logical position at the RTYPE record).
      subroutine prepare
      implicit none
      integer, parameter :: L1F = 10
      integer :: stime
      character(8) :: rtype
      stime = 12345
      open(L1F, file='gap_unf_fortran_read_after_cpp.dat',
     &     status='replace', form='unformatted')
      write(L1F) stime
      rtype = 'RBE2    '
      write(L1F) rtype
      write(L1F) 401, 32, 123456, 31
      close(L1F)
      open(L1F, file='gap_unf_fortran_read_after_cpp.dat',
     &     status='old', form='unformatted',
     &     action='read', position='rewind')
      read(L1F) stime
      end
