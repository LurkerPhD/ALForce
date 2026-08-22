c     Converted to C++ (mimics RIGID_ELEM_PROC).  Loop twice:
c     read RTYPE (record), dispatch to the native-Fortran RBE2_PROC which
c     reads the next data record on the same unit.  The converted read
c     consumes a record without advancing the Fortran runtime's logical
c     position, so the native read re-reads the consumed record — and on
c     the second iteration the converted side's tracked offset is stale.
      subroutine rigid_loop
      implicit none
      integer, parameter :: L1F = 10
      character(8) :: rtype
      integer :: iochk, i
      do i = 1, 2
        read(L1F, iostat=iochk) rtype
        if (iochk /= 0) then
          write(6, *) 'RIGID iostat=', iochk
          return
        endif
        write(6, *) 'RIGID iter=', i, ' rtype=', rtype
        call rbe2_proc
      enddo
      end
