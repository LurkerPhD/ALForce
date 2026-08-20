C gap_alt_return_char_arg/main.f
C Calls ENTRY KCONV with an alternate return and an INTEGER literal
C actual (8) for the N dummy.  The alternate-return placeholder in the
C callee's param list must not shift the call-site argument indexes —
C otherwise the literal 8 is classified as the CHARACTER dummy's hidden
C length and N receives a garbage fstring<8>(8) temporary (NASTRAN-95
C mis/ffread.f CALL K82FP(*3100,SAVE(KK),8,RC(KK),INT)).
      PROGRAM MAIN
      CHARACTER*8 S
      REAL R
      INTEGER I
      S = 'ABC'
      R = 0.0
      I = 0
      CALL KCONV (*10, S, 8, R, I)
      WRITE(*,*) 'OK I=', I
      STOP
   10 WRITE(*,*) 'ALT-RETURN'
      END
