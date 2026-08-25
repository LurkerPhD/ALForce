c     Native Fortran continuation after the converted C++ REWIND: reads
c     the STIME record (record 1) on the SAME connection that the
c     converted sload_read left rewound, and does NOT close — the
c     converted read2() must then resume AFTER this record (record 2).
      subroutine advance
      implicit none
      integer, parameter :: L1W = 10
      integer :: xtime, iochk
      read(L1W, iostat=iochk) xtime
      if (iochk /= 0) then
        write(6, '(a,i6)') 'ADV: iostat=', iochk
      else
        write(6, '(a,i12)') 'ADV: xtime=', xtime
      endif
      end
