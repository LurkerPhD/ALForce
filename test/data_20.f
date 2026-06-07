      program prog
      parameter(one=1)
      complex cnum
      data cnum /(one,2)/
      write(6, '(2f5.1)') cnum
      end
