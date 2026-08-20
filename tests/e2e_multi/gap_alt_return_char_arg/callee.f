C gap_alt_return_char_arg/callee.f
C SUBROUTINE CONV + ENTRY KCONV.  Both carry an alternate return (*) as
C their FIRST dummy, then a CHARACTER*8 / REAL array dummy — mirroring
C NASTRAN-95 mis/a82int.f (ENTRY K82FP (*,C,N,B,INT)).
      SUBROUTINE CONV (*,A,N,B,INT)
      CHARACTER*8 C
      REAL A(2)
      INTEGER N, INT
      REAL B
      A(1) = 1.0
      A(2) = 2.0
      IF (N .GT. 8) GOTO 99
      INT = N
      B = A(1) + FLOAT(N)
      RETURN
   99 WRITE(*,*) 'N.GT.8:', N
      RETURN 1
      ENTRY KCONV (*,C,N,B,INT)
      IF (N .GT. 8) GOTO 99
      INT = N
      B = FLOAT(N)
      RETURN
      END
