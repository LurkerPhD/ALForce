      program prog
      character buf*48
      buf = 'abcdefghijklmnopqrstuvwx'
      write(6, '(3a)') '[', buf, ']'
      write(buf, *) 123
      write(6, '(3a)') '[', buf, ']'
      write(buf, *) 1000000, 2000000
      write(6, '(3a)') '[', buf, ']'
      end
