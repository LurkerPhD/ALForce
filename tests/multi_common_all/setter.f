c     setter.f — declares COMMON /data/ with 2 variables
c     Sets values via its own names
      subroutine set_data()
      common /data/ a, b
      integer a
      real b
      a = 100
      b = 2.718
      write(6, '(a,i4,f8.3)') 'set:', a, b
      end
