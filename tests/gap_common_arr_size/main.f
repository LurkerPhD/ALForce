      program main
      common /bigcom/ z(1)
      integer z
      call fill(z)
      write(*,*) z(100), z(500)
      end
