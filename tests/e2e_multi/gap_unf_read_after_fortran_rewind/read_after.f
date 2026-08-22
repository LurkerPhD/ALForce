c     Converted to C++ (see f2c_convert.txt).  Reads the first data
c     record that follows the STIME record already consumed by the
c     native-Fortran side.  A converted READ must continue from the
c     Fortran runtime's current file position (record 2), not rewind to
c     the file start and hit the 4-byte STIME record (EOF).
      subroutine read_after
      implicit none
      integer, parameter :: L1H = 10
      integer :: gr, comp
      integer :: iochk
      real(8) :: ysv
      read(L1H, iostat=iochk) gr, comp, ysv
      if (iochk /= 0) then
        write(6, '(a,i6)') 'READ_AFTER: iostat=', iochk
      else
        write(6, '(a,i4,i4,f12.6)') 'READ_AFTER: ok', gr, comp, ysv
      endif
      close(L1H)
      end
