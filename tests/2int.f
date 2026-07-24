
      

      
      program main
      integer gm2def(1:40)
     
      gm2def(1:40) = (/
     *  9801 ,  98 ,  506 , 1 , ! CFAST
     *  9301 ,  93 ,  607 , 1 , ! CFASTP
     *  8308 ,  83 ,  405 , 2 , ! CHBDYE
     * 10808 , 108 ,  406 , 2 , ! CHBDYG
     * 10908 , 109 ,  407 , 2 , ! CHBDYP
     *  2008 ,  20 ,  703 , 1 , ! CIFHEX
     *  1808 ,  18 ,  702 , 1 , ! CIFPENT
     *  2908 ,  29 ,  704 , 1 , ! CIFQDX
     *  1708 ,  17 ,  701 , 1 , ! CIFQUAD
     *  1001 ,  10 ,   65 , 1 /)! CMASS1
      !定义数组中的指不是函数 转出来应该三gm2def(num)={,,,,,,,,}
      write(*,*) gm2def
      gm2def(3:5) = (/
     *  999 ,  999 ,  999/)
      write(*,*) gm2def
      write(*,*)'sizeof error'
      end