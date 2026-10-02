      PROGRAM P
      INTEGER            N, M
      PARAMETER          ( N = 5 )
      EXTERNAL           TRYIT2, SEL
      M = -1
      CALL TRYIT2( N, SEL, M )
      IF( M .NE. 2 ) THEN
         WRITE(*,'(A,I0)') 'BAD M=', M
      ELSE
         WRITE(*,'(A,I0)') 'OK M=', M
      END IF
      END
