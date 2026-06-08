      Subroutine sub
        DOUBLE PRECISION   DIAG1 , DIAG2 , TEMP
        DOUBLE COMPLEX     OFFDIA
        TEMP     = DIAG1*DIAG2 - OFFDIA*CONJG(OFFDIA)
        write(*,*)TEMP
        end
      program main
          call sub
      end