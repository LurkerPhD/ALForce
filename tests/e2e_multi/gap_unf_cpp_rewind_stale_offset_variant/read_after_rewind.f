c     Native Fortran continuation after the converted C++ REWIND:
c     reads the STIME record (record 1) on the SAME connection that the
c     converted sload_read left rewound.  If the C++ REWIND did not move
c     the Fortran runtime's logical position back to BOF, this native
c     READ resumes at the end of record 2 (byte 36 == EOF) and fails
c     with IOSTAT=-1.
      subroutine read_after_rewind
      implicit none
      integer, parameter :: L1W = 10
      integer :: xtime, iochk
      read(L1W, iostat=iochk) xtime
      if (iochk /= 0) then
        write(6, '(a,i6)') 'AFTER_REWIND: iostat=', iochk
      else
        write(6, '(a,i12)') 'AFTER_REWIND: ok', xtime
      endif
      close(L1W)
      end
