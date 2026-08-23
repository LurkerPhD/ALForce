c     Mimics MYSTRAN L1F setup: write STIME + 2 x (RTYPE + data records),
c     then reopen with READ_STIME (native Fortran consumes the 4-byte STIME
c     record, leaving the logical position at the first RTYPE record).
c     Two rounds so the C++/Fortran interleaved read happens twice.
      subroutine prepare
      implicit none
      integer, parameter :: L1F = 10
      integer :: stime
      character(8) :: rtype
      stime = 12345
      open(L1F, file='gap_unf_alt_read_cpp_fortran.dat',
     &     status='replace', form='unformatted')
      write(L1F) stime
      rtype = 'RBE2    '
      write(L1F) rtype
      write(L1F) 401, 32, 123456, 31
      rtype = 'RBE3    '
      write(L1F) rtype
      write(L1F) 402, 33, 654321, 30
      close(L1F)
      open(L1F, file='gap_unf_alt_read_cpp_fortran.dat',
     &     status='old', form='unformatted',
     &     action='read', position='rewind')
      read(L1F) stime
      end
