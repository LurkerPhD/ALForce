      PROGRAM P
      INTEGER            N, M
      PARAMETER          ( N = 5 )
      EXTERNAL           TRYIT4, SEL
      M = -1
      CALL TRYIT4( N, SEL, M )
      IF( M .NE. 2 ) THEN
         WRITE(*,'(A,I0)') 'BAD M=', M
      ELSE
         WRITE(*,'(A,I0)') 'OK M=', M
      END IF
      END
