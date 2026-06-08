      SUBROUTINE foo        
      IMPLICIT INTEGER (A-Z)        
      DATA    PLT1 /  4HPLT1/        
      print*,'Im foo'
      GO TO 100        
      ENTRY bar      
      print*,'Im bar', PLT1
 100  RETURN        
      END        

      program main
      call foo
      call bar
      end
