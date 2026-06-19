c     Shared COMMON data — stays as native Fortran.
c     Provides set_data() which writes values to COMMON /data/.
      subroutine set_data()
      common /data/ count, value
      integer count
      double precision value
      count = 42
      value = 3.14159d0
      write(6, '(a,i3,f10.6)') 'set: ', count, value
      end
