C     The callee declares the dummy as CHARACTER*8 C(10) -- a different
C     ELEMENT LENGTH from the caller's CHARACTER*4 CARD(20), and a
C     different element count.  The two cover the same 80 bytes.
      SUBROUTINE SETCARD (C)
      CHARACTER*8 C(10)
      C(1) = 'ABCDEFGH'
      C(2) = 'IJKLMNOP'
      END
