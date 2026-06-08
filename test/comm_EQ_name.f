      SUBROUTINE sub
     
      
      COMMON /E1/ A(6,2),kera
    
      INTEGER A,B
      INTEGER EQUIV(12)
      EQUIVALENCE (A(1,1),EQUIV(1))
      INTEGER E1
      EQUIVALENCE (E1,EQUIV(1)) !1.用2次共享内存地址会导致e1.allocate未定义
      write(*,*),'1.用2次共享内存地址会导致e1.allocate未定义'
      B = E1 !2.块与变量重名赋值会赋给块
      write(*,*),'2.块与变量重名赋值会赋给块'
     
      end

      program main
            call sub
      end
   