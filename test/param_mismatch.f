      
      !too many arguments in function call
      function mchar( khar )!函数定义于mchar.f 调用于pckbcd.f
      integer khar, mchar 
      mchar = khar
      return
      end function mchar
      program main
      call mchar( 4h**** ) !在整形函数中传入未知字符串转换出代码会额外转出长度

      write(*,*)'error'
      
      end
      