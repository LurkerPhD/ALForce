      function fun(num)
      character*1 fun
      fun = 'x'
      if (num .eq. 1) fun(1:1) = 'y'
      end

      program prog
      character*1 cret, fun
      cret=fun(1)
      write(6, *) cret
      end