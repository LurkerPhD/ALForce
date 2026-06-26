      SUBROUTINE BARD
            
      ASSIGN 305 TO K OR M
      
      GO TO K OR M, (305,640,465,750)
C
C     DETERMINE IF THERE ARE NON-ZERO PIN FLAGS.
C
  305 print*, "BARD: 305"
  640 print*, "BARD: 640"
  465 print*, "BARD: 465"
  750 print*, "BARD: 750"
  
      DO 395 I = 1,2
            print*, "BARD: DO 395 I = ", I
  395 CONTINUE
      RETURN
      END

      program test
          call BARD
      end program test
