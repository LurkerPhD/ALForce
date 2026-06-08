       PROGRAM TESTALT 
        N = 2
        i = 33
       CALL RANK2 ( *78, N, *9, i ) 
       WRITE (*,*) 'OK - Normal Return [n=0]' 
       STOP 
78     WRITE (*,*) 'Minor - 1st alternate return [n=1]' 
       STOP 
9     WRITE (*,*) 'Major - 2nd alternate return [n=2]' 
       END

       SUBROUTINE RANK2 ( *, N, *, i ) 
       integer ret
       ret = 2
       IF ( N .EQ. 0 ) ret = 0 
       IF ( N .EQ. 1 ) ret = 1
       RETURN ret 
       END
