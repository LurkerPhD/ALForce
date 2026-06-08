      integer function ifuni
      save num, num2
      num = 1
      num2 = -40
      ifuni = num + num2
      return
      entry ifunc
      num = num + num
      num2 = num2 + 20
      ifunc = num + num2
      end

      program prog
      write(6, *) ifuni()
      write(6, *) ifunc()
      write(6, *) ifunc()
      write(6, *) ifuni()
      write(6, *) ifunc()
      write(6, *) ifunc()
      end
