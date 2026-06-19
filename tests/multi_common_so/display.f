c     Display subroutine — stays as native Fortran.
c     Reads values from COMMON /data/ set by set_data().
      subroutine display()
      common /data/ count, value
      integer count
      double precision value
      write(6, '(a,i3,f10.6)') 'got: ', count, value
      end
