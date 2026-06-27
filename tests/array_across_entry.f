      SUBROUTINE BASGLB 
      DIMENSION TL(3,3)
      ENTRY FDCSTM
      TL(3,3) = 1.0
      print *, TL(3,3)
      END


      PROGRAM MAIN
            call BASGLB
            call FDCSTM
      end program MAIN