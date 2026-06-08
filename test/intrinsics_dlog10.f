      program bla
      
      DOUBLE PRECISION x, result
      x = 100.0D0
      result = dlog10(x)  ! 计算 log10(100) = 2.0
      print*, result
      result = log10(x)  ! 计算 log10(100) = 2.0
      print*, result
      end