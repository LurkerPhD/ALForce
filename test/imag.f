      program prog
      COMPLEX z
      real :: im

      z = (3.0, 4.0)  ! 定义复数 z = 3 + 4i
      im = imag(z)

      print*,im
      end
