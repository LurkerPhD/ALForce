C gap_xcsa_2 — file 1: IMPLICIT INTEGER (A-Z)
C ZCOM and CARD are INTEGER due to implicit typing.
      SUBROUTINE XCSA_WRITER
      IMPLICIT INTEGER (A-Z)
      COMMON /BLANK/ ZCOM, CARD(20)
C Set values via the implicit-integer view
      ZCOM  = 0
      CARD(1) = 42
      CARD(2) = 99
      PRINT *, 'WRITER done'
      END
