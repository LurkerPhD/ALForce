c     Converted to C++ (see f2c_convert.txt) — the SLOAD_PROC analog.
c     Reads the data record (record 2) that follows the STIME record
c     consumed by native Fortran, then REWINDs and returns WITHOUT
c     closing the unit.  The subsequent reads happen on the SAME open
c     connection: native advance() consumes the STIME record (record 1),
c     then the converted read2() must continue at record 2 — the
c     runtime's logical position after the native read, NOT the stale
c     pre-REWIND position (EOF) and NOT the post-REWIND BOF.
c
c     Discriminating variant: the parent case only distinguishes
c     "runtime logical position not reset" via the next CONVERTED read.
c     A proxy fix that makes the converted read trust a local offset
c     (instead of re-seeding from the runtime's FTELL) would pass the
c     parent — here the native advance() moves the runtime position
c     between REWIND and the converted read2(), so only a fix that
c     synchronizes the Fortran runtime's own logical position
c     (delegated REWIND) lets read2() resume at record 2.
      subroutine sload_read
      implicit none
      integer, parameter :: L1W = 10
      integer :: setid, spoint, iochk
      real(8) :: fmag
      read(L1W, iostat=iochk) setid, spoint, fmag
      if (iochk /= 0) then
        write(6, '(a,i6)') 'SLOAD_READ: rec iostat=', iochk
      else
        write(6, 100) 'SLOAD_READ: rec', setid, spoint, fmag
  100   format(a,i4,i4,f12.6)
      endif
      rewind(L1W)
      end
