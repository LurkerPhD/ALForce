c     reader.f — declares COMMON /data/ with 3 DIFFERENT variables
c     Reads values set by setter.f through its own names
      subroutine show_data()
      common /data/ x, y, z
      integer x
      real y, z
      write(6, '(i4, 2f8.3)') x, y, z
      end
