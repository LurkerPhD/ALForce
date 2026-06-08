      subroutine sub1(num)
      num =231
      end

      subroutine sub2(num)
      call sub1(num)
      end

      program prog
      call sub2(num)
      write(6, '(i2)') num*2
      end
