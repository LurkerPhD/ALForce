      SUBROUTINE BASGLB
      ASSIGN 90 TO IEXIT

      ENTRY FDCSTM (ICSTM)
C     ====================
C
      ASSIGN 50 TO IEXIT
   50 continue
   90 continue
      END


      PROGRAM MAIN
            call BASGLB
      end program MAIN