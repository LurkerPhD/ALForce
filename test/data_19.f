      program prog
      complex cnums(2)
      data cnums /(1.0,2.0),(3.0,4.0)/
      write(6, '(2f5.1)') cnums(1)
      write(6, '(2f5.1)') cnums(2)
      end
