      
  
      
      program main
        integer i,a,b
        parameter(i=1)
     
        if(i.eq.1)then
        call con1(a,b)
        end if
       call con1(a,b)
       contains

       subroutine con1(a,b)!contains转出来的 lambda出现在第一个调用位置如果第一次调用到if中后面的调用缺少函数定义
        integer a,b 
       write(*,*)'error'
       end subroutine

      end