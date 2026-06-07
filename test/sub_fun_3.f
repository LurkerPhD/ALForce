      subroutine sub(f)
      end

      function fun(x)
      fun = -x
      end

      program prog
      x = 5.0
      y = fun(x)
      write(6, '(f5.1)') y
      call sub(fun)
      end
