C     A CHARACTER array actual whose ELEMENT LENGTH differs from the
C     dummy's, associated by sequence (F2018 15.5.2.4 / 19.3.4): the 20
C     four-byte elements and the 10 eight-byte ones are the same storage.
C
C     NASTRAN-95's mds/ff.f is the corpus case: it declares
C     CHARACTER*4 CARD(20) and calls FFREAD, whose dummy is
C     CHARACTER*8 CARD(10).
      PROGRAM PCALLER
      CHARACTER*4 CARD(20)
      INTEGER I
      DO 10 I = 1, 20
        CARD(I) = '....'
   10 CONTINUE
      CALL SETCARD (CARD)
      DO 20 I = 1, 4
        WRITE (*,'(A)') CARD(I)
   20 CONTINUE
      END
