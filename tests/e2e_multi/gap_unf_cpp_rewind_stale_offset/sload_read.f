c     Converted to C++ (see f2c_convert.txt) — the SLOAD_PROC analog.
c     Reads the data record that follows the STIME record consumed by
c     native Fortran, then REWINDs and re-reads the STIME record (the
c     XTIME check in SLOAD_PROC).
c
c     Bug: on an adopted (Fortran-opened) unformatted unit, the
c     converted C++ REWIND only rewinds the stdio stream — the tracked
c     pread offset / Fortran runtime logical position is left at the
c     previous read's end.  The next converted READ re-seeds its pread
c     offset from that stale position (FTELL), so with a single data
c     record (file ends right after record 2) the read lands at EOF and
c     fails with IOSTAT=-1 (MYSTRAN *ERROR 904 SLOAD FILE).
      subroutine sload_read
      implicit none
      integer, parameter :: L1W = 10
      integer :: setid, spoint, xtime, iochk
      real(8) :: fmag
      read(L1W, iostat=iochk) setid, spoint, fmag
      if (iochk /= 0) then
        write(6, '(a,i6)') 'SLOAD_READ: rec iostat=', iochk
      else
        write(6, 100) 'SLOAD_READ: rec', setid, spoint, fmag
  100   format(a,i4,i4,f12.6)
      endif
      rewind(L1W)
      read(L1W, iostat=iochk) xtime
      if (iochk /= 0) then
        write(6, '(a,i6)') 'SLOAD_READ: xtime iostat=', iochk
      else
        write(6, '(a,i12)') 'SLOAD_READ: xtime', xtime
      endif
      close(L1W)
      end
