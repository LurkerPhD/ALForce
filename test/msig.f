      
      subroutine msgi(a,b,c,d,e,f,g,h)
        INTEGER  b,c,d,e,f,g,h
        CHARACTER*12    a
        
      end
      program main
        CHARACTER*12    MSGNAM 
        INTEGER  uwm
        call msgi (msgnam,5269,2,uwm,0,0,0,0) !传参数量与外部函数不一致
        write(*,*)"0,转出来成指针了"
      end