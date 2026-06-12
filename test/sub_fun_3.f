      subroutine sub(f)
      print*, f(-333)
      end

      function fun(ix)
      fun = -ix
      end

      program prog
      external fun
      iix = -123
      call sub(fun)
      y = fun(iix)
      print*, iix, y 
      end
