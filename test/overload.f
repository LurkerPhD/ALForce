      subroutine sub(x,y)
  
      character*1 x(*)  
      character*1 y(*)
      integer intbytes=1
      y(1:1)=x((1-1)*intbytes+1)
      write(*,*)y(1:1)
      end    
      
      program main
      character*1 x,y
  
      dimension x(3),y(3)
      data x /'1','2','3'/
      data y /'1','2','3'/
          call sub  (x,y)
      end
     
    
      
      
      
