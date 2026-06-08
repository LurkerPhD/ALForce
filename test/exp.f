      
   

      subroutine  sub2 
        implicit none
        real*8 tanh, x
        tanh(x)=(exp(x)-exp(-x))/(exp(x)+exp(-x))
        write(*,*)tanh(x)
      end
      
      
      
      
      
      program main
       
      

        call sub2

      end