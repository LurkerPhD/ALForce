c     Converted to C++ (see f2c_convert.txt).  Reads the data record
c     (record 2) that follows the STIME record consumed by the native
c     advance() — the record the converted REWIND + native read must
c     land on.  With the runtime logical position stale at the end of
c     record 2 this read lands at EOF (gfortran IOSTAT=-1) or mid-record
c     garbage (ifort); with a local-offset trust it re-reads record 1.
      subroutine read2
      implicit none
      integer, parameter :: L1W = 10
      integer :: setid, spoint, iochk
      real(8) :: fmag
      read(L1W, iostat=iochk) setid, spoint, fmag
      if (iochk /= 0) then
        write(6, '(a,i6)') 'READ2: iostat=', iochk
      else
        write(6, 100) 'READ2: rec', setid, spoint, fmag
  100   format(a,i4,i4,f12.6)
      endif
      close(L1W)
      end
