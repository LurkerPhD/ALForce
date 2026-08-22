c     Native Fortran.  Mimics RBE2_PROC: reads the 16-byte data record
c     that follows the RTYPE record consumed by the C++ side.
      subroutine rbe2_proc
      implicit none
      integer, parameter :: L1F = 10
      integer :: iochk, reid, dgid, ddof, igid
      read(L1F, iostat=iochk) reid, dgid, ddof, igid
      if (iochk /= 0) then
        write(6, '(a,i6)') 'RBE2: iostat=', iochk
      else
        write(6, '(a,i4,i4,i8,i4)') 'RBE2: ok', reid, dgid, ddof, igid
      endif
      end
