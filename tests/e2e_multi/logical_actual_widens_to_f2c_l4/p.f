      PROGRAM P
      INTEGER            M
      EXTERNAL           PROBE, TRYIT, TRYIT2, TRYIT3
      M = -1
      CALL TRYIT( 5, 2, M )
      WRITE(*,'(A,I0)') 'RELATIONAL M=', M
      M = -1
      CALL TRYIT2( M )
      WRITE(*,'(A,I0)') 'LITERALS   M=', M
      M = -1
      CALL TRYIT3( M )
      WRITE(*,'(A,I0)') 'VARIABLE   M=', M
      END
