      program prog
      character strings*10
      common /com/ strings(2)
      strings(1) = 'hello'
      strings(2) = 'hello'
      write(6, '(l1)') strings(1) .eq. strings(2)
      end
