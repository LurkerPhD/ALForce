      program prog
      common /com/ num
      save /com/
      num = 42
      write(6, '(i3)') num
      end
