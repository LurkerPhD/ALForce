      PROGRAM COMPUTED_GOTO_LOOP
      
      assign 140 to IRET
      GO TO IRET, (140, 190)
      do 100 i = 1, 2
          write(*,*) 'Iteration ', i
  100  CONTINUE
      
  140 CONTINUE
      WRITE(*, *) '  -> Jumped to label 140 (IRET = 1)'
      GOTO 999
      
  190 CONTINUE
      WRITE(*, *) '  -> Jumped to label 190 (IRET = 2)'
      
  999 CONTINUE
      WRITE(*, *) '  Done with this iteration'
      WRITE(*, *)
      
      WRITE(*, *) 'All iterations complete.'
      STOP
      END