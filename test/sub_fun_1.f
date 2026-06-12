      subroutine sub(f)
            print*, f(-333)
      end

      function fun(ix)
      fun = -ix
      end

      program prog
      IIx = -123
      y = fun(IIx)
      call sub(fun)
      print*, IIx, y 
      end
