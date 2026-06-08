      program  prog
        parameter(maxproc    =  512)
        Integer a
        Integer b(2,2)
        pointer(ptr1, a(maxproc,*))
        ptr1 = malloc(maxproc*3)
        a(1,1) = -3
        ! 由于fortran和fable转换后的cpp对于内存地址分配方式不同，(还有可能和编译器相关)
        ! 这里的ptr1地址也没有可比性，这里去掉了地址的打印，只比较指向的值
        print*,a(1,1)
        b(1,1) = 10
        b(2,2) = 11
        ptr1 = loc(b)
        print*,a(1,1)
        ptr1 = loc(b(2,2))
        print*,a(1,1)
      end
