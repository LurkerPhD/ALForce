      program prog
            integer num1(3), num2(3)
            real num3(3), num4(3)
      equivalence(num1, num3)
      equivalence(num2(1), num4(1))
      num1 = 12
      write(6, *) num3
      num2 = 34
      write(6, *) num4
      end
