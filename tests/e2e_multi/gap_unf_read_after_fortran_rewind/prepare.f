c     Mimics MYSTRAN FILE_OPEN with RW_STIME='WRITE_STIME' followed by
c     reopen with 'READ_STIME': the L1H file starts with an STIME record,
c     then (grid, comp, ysv) data records.  The STIME record is consumed
c     here (native Fortran), so a later READ on the same unit must start
c     at the first data record — mirroring LINK0 -> YS_ARRAY.
      subroutine prepare
      implicit none
      integer, parameter :: L1H = 10
      integer :: stime, gr, comp
      real(8) :: ysv
      stime = 12345
      open(L1H, file='gap_unf_read_after_fortran_rewind.dat',
     &     status='replace', form='unformatted')
      write(L1H) stime
      write(L1H) 4, 1, 1.002d0
      write(L1H) 5, 1, 0.00386d0
      close(L1H)
      open(L1H, file='gap_unf_read_after_fortran_rewind.dat',
     &     status='old', form='unformatted',
     &     position='rewind')
      read(L1H) stime
      end
