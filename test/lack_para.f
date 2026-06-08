      subroutine func(a, str)
		    INTEGER a
        CHARACTER str
        WRITE(*,*) a, str
      end     

      PROGRAM main
        INTEGER a,c
        a=1
        c=1
        call func(a, 'a') ! 转换丢失str_cref("a").len()
        call func(a, 'b') ! 转换没有问题
        call func(a, 'c') ! 转换丢失str_cref("c").len()
      END

