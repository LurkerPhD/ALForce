      SUBROUTINE MYENT(N)
      IMPLICIT INTEGER (A-Z)
      EXTERNAL LSHIFT, ANDF, ORF
      CALL SUB1
      RETURN
C     ENTRY shares body that calls SUB1 (implicit external, cross-file)
      ENTRY MYENT2(M)
      CALL SUB1
      RETURN
      END
