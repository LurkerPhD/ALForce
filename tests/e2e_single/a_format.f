      PROGRAM A_FORMAT
C
C     Test Fortran A format for CHARACTER data.
C     When writing CHARACTER variables with A format (e.g. WRITE(*,'(A4)')),
C     Fortran uses left-justification and width-based character handling.
C     The deepf2c runtime must match this behavior.
C
      CHARACTER*4 KA1, KA2, KA3
      CHARACTER*8 KC1, KC2
      CHARACTER*4 KA
      REAL A, B, C(2)
      INTEGER I
      COMMON /SYSTEM/ IDUM1(38), NCPW
C
      NCPW = 4
C
C     === Test 1: WRITE character with A4 format ===
C     Fortran left-justifies: 'AB  ' not '  AB'
C
      KA = 'AB'
      WRITE(*, 10) KA
   10 FORMAT (A4)
C
C     === Test 2: Two A4 chars merged to A8 ===
C     (simulates the a42a8->k42k8 entry point)
C
      KA1 = 'ABCD'
      KA2 = 'EFGH'
      CALL K42K8(KA1, KA2, KC1)
      WRITE(*, 20) KC1
   20 FORMAT (A8)
C
C     === Test 3: K42A8: chars to BCD (float) ===
C
      KA1 = 'ABCD'
      KA2 = 'EFGH'
      CALL K42A8(KA1, KA2, C)
      WRITE(*, 30) C(1), C(2)
   30 FORMAT (2A4)
C
C     === Test 4: A82K8: BCD to char ===
C
      A = 0.0
      B = 0.0
      C(1) = 1.0
      C(2) = 2.0
      CALL A82K8(C, KC2, I)
      WRITE(*, 20) KC2
C
      END
C
C     Include the a42a8 source with its ENTRY points
      SUBROUTINE A42A8 (A,B,C)
      CHARACTER*4     KA,    KB
      CHARACTER*8     KC,    D
      REAL            A,     B
      REAL            C(2)
      COMMON /SYSTEM/ DUMMY(40), NCPW
C
      WRITE (D,10) A,B
      IF (NCPW .LT. 8) READ (D,10) C(1),C(2)
      IF (NCPW .GE. 8) READ (D,20) C(1)
   10 FORMAT (2A4)
   20 FORMAT ( A8)
      RETURN
C
      ENTRY A42K8 (A,B,KC)
      WRITE (KC,10) A,B
      RETURN
C
      ENTRY A42K4 (A,KA,NOTUSE)
      WRITE  (KA,30) A
   30 FORMAT (A4)
      RETURN
C
      ENTRY A82K8 (C,KC,NOTUSE)
      IF (NCPW .LT. 8) WRITE (KC,10) C(1),C(2)
      IF (NCPW .GE. 8) WRITE (KC,20) C(1)
      RETURN
C
      ENTRY K42K8 (KA,KB,KC)
      WRITE (KC,10) KA,KB
      RETURN
C
      ENTRY K42A8 (KA,KB,C)
      WRITE (D,10) KA,KB
      IF (NCPW .LT. 8) READ (D,10) C(1),C(2)
      IF (NCPW .GE. 8) READ (D,20) C(1)
      RETURN
C
      ENTRY K42A4 (KA,A,NOTUSE)
      READ (KA,30) A
      RETURN
C
      ENTRY K82A8 (KC,C,NOTUSE)
      IF (NCPW .LT. 8) READ (KC,10) C(1),C(2)
      IF (NCPW .GE. 8) READ (KC,20) C(1)
      RETURN
      END
