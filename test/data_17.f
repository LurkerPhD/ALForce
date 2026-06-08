      program prog
      complex cnum1
      complex*8 cnum2, cnum3
      data cnum1, cnum2 /(1,2), (3,4)/
      data cnum3 /(5,6)/
      write(6, *) cnum1
      write(6, *) cnum2
      write(6, *) cnum3
      end
