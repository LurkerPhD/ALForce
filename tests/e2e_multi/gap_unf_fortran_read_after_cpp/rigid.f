c     Converted to C++ (see f2c_convert.txt).  Mimics RIGID_ELEM_PROC:
c     read RTYPE (record 2), then dispatch to the native-Fortran
c     RBE2_PROC which reads the next data record (record 3) on the same
c     unit.  The converted read consumes record 2 without advancing the
c     Fortran runtime's logical position, so the native read re-reads
c     record 2 and fails with IOSTAT 5016.
      subroutine rigid
      implicit none
      integer, parameter :: L1F = 10
      character(8) :: rtype
      integer :: iochk
      read(L1F, iostat=iochk) rtype
      if (iochk /= 0) then
        write(6, '(a,i6)') 'RIGID: rtype iostat=', iochk
        return
      endif
      write(6, '(a,a,a)') 'RIGID: rtype=[', rtype, ']'
      call rbe2_proc
      end
