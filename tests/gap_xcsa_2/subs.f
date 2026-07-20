C gap_xcsa_2 — file 2: no IMPLICIT INTEGER
C ZCOM defaults to REAL, CARD defaults to REAL array.
C This creates a type mismatch when linked with main.cpp
C where ZCOM/CARD are INTEGER.
      SUBROUTINE XCSA_READER
      COMMON /BLANK/ ZCOM, CARD(20)
      PRINT *, 'CARD(1)=', CARD(1)
      PRINT *, 'CARD(2)=', CARD(2)
C If COMMON layout is correct, CARD(1)=42.0, CARD(2)=99.0
      IF (ABS(CARD(1) - 42.0) .LT. 0.001) THEN
        PRINT *, 'PASS'
      ELSE
        PRINT *, 'FAIL: CARD(1)=', CARD(1)
      ENDIF
      END
