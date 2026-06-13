      subroutine sub(BETA)
        COMPLEX BETA(*)
        REAL SBETA,SCALE,BNRM
        parameter(SCALE=2.0)
        parameter(BNRM=1.1)
        INTEGER JC
        DATA JC/2/
       
      SBETA = ( SCALE*REAL(BETA( JC ) ))*BNRM
      write(*,*)SBETA
      end
      program main
      COMPLEX BETA
 
      dimension BETA(3)
      BETA(2)=(1,2)

      call sub(BETA)

      end