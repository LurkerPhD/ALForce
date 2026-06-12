      function ifun(iarg)
      ifun = 12
      call sub(ifun, iarg)
      end

      subroutine sub(n1, n2)
      write(6, *) n1, n2
      end

      program prog
      y = ifun(34)            ! 先计算
      write(6, *) y           ! 再打印
      end
