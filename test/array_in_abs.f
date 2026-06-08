      program main  !传入实数型的double无法使用
        REAL a,b
        dimension b(3)
        a = 0
        b(1) = 1
        b(2) = 2
        b(3) = 3
        a=maxval(abs(b))
        write(*,*)a
      end
      