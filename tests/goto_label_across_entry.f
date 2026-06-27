      SUBROUTINE BASGLB 
      ENTRY GBTRAN
      ASSIGN 50 TO IEXIT
      GO TO IEXIT, (90,240,50)
   50 print *, '50'
      RETURN
   90 print *, '90'
      RETURN
  240 print *, '240'
      RETURN
      GO TO 50
      ENTRY GLBBAS 
      GO TO 50
      END

      program main
        call basglb
      end program main
