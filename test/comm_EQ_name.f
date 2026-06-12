      SUBROUTINE sub
     
      
      COMMON /E1/ A(6,2),kera
    
      INTEGER A,B
      INTEGER EQUIV(12)
      EQUIVALENCE (A(1,1),EQUIV(1))
      INTEGER E1
      EQUIVALENCE (E1,EQUIV(1)) ! sharing memory addr via EQUIVALENCE + COMMON
      write(*,*),'test: sharing comm-block addr via equivalence'
      B = E1 ! block-name overlaps with variable name
      write(*,*),'test: block name overlaps variable name'
     
      end

      program main
            call sub
      end
   