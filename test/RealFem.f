      program main
        
        real*8 geom
        dimension geom(7)
        integer lbmsct=1

      geom(2)=real(lbmsct,8)
      write(*,*)"real类型强转的8精度转成c++应该去掉"
      end