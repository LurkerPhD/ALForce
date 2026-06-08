      program prog
      logical test_var, j
      test_var = .true.
      n = 2
      j = .false.
      CALL RANK 
     1 ( N, *8, *900, j, *1000) 
      goto 900
      WRITE (*,*) 'OK - Normal Return' 
      STOP 
8     WRITE (*,*) 'Minor - 1st alternate return' 
      STOP 
900     WRITE (*,*) 'Major - 2nd alternate return' 
      N=3
      CALL RANK 
     1 ( N, *8, *900, j, *1000) 
      STOP 
1000    WRITE (*,*) 'Most - 3nd alternate return' 
      STOP 
      END

      SUBROUTINE RANK ( N, *, *, i, *) 
            logical i
            integer return_code
            IF ( N .EQ. 0 ) RETURN 
            IF ( N .EQ. 1 ) then 
                RETURN 1 
            endif
            IF ( N .EQ. 2 ) return_code = 25
            IF ( N .EQ. 2 ) RETURN 2
            RETURN 3
      END 
