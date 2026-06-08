      SUBROUTINE DEPBUG(a,b,c,d,e)
          
      INTEGER  b,e
      
            
            end
      program main
      INTEGER  IPOINT, IZ,NNN
      POINTER ( DYNWORKOFF4PTR, IZ(*) )
      CALL DEPBUG(4HEDGT,2950,IZ(IPOINT),NNN,3)!第一个参数转出来不能以const char*字符串的形式要以 char*的字符数组的形式定义
      write(*,*)4HEDGT
      end