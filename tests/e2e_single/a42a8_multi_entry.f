c     Test: a42a8 multi-entry subroutine with CHARACTER internal I/O
c
c     Tests ENTRY points that use CHARACTER variables as internal file
c     targets for A-format WRITE/READ. The subroutine converts between
c     A4 (4-byte BCD) and A8 (8-byte BCD) formats, and between BCD
c     and CHARACTER formats.
c
      SUBROUTINE A4 2 A8 (A,B,C)
      CHARACTER*4     KA,    KB
      CHARACTER*8     KC,    D
      REAL            A,     B
      REAL            C(2)
      COMMON /SYSTEM/ DUMMY(40), NCPW

      WRITE (D,10) A,B
      IF (NCPW .LT. 8) READ (D,10) C(1),C(2)
      IF (NCPW .GE. 8) READ (D,20) C(1)
 10   FORMAT (2A4)
 20   FORMAT ( A8)
      RETURN

      ENTRY A4 2 K8 (A,B,KC)
      WRITE (KC,10) A,B
      RETURN

      ENTRY A4 2 K4 (A,KA,NOTUSE)
      WRITE  (KA,30) A
 30   FORMAT (A4)
      RETURN

      ENTRY A8 2 K8 (C,KC,NOTUSE)
      IF (NCPW .LT. 8) WRITE (KC,10) C(1),C(2)
      IF (NCPW .GE. 8) WRITE (KC,20) C(1)
      RETURN

      ENTRY K4 2 K8 (KA,KB,KC)
      WRITE (KC,10) KA,KB
      RETURN

      ENTRY K4 2 A8 (KA,KB,C)
      WRITE (D,10) KA,KB
      IF (NCPW .LT. 8) READ (D,10) C(1),C(2)
      IF (NCPW .GE. 8) READ (D,20) C(1)
      RETURN

      ENTRY K4 2 A4 (KA,A,NOTUSE)
      READ (KA,30) A
      RETURN

      ENTRY K8 2 A8 (KC,C,NOTUSE)
      IF (NCPW .LT. 8) READ (KC,10) C(1),C(2)
      IF (NCPW .GE. 8) READ (KC,20) C(1)
      RETURN
      END

      PROGRAM MAIN
      REAL A, B, C(2)
      CHARACTER*4 KA, KB
      CHARACTER*8 KC

c     Set NCPW = 4 (32-bit words, i.e. < 8)
      COMMON /SYSTEM/ DUMMY(40), NCPW
      NCPW = 4

c     Test 1: A4_2_A8 - merge two A4 words to one A8 word
      A = 1.0
      B = 2.0
      C(1) = 0.0
      C(2) = 0.0
      CALL A4 2 A8 (A, B, C)
      WRITE (*, 100) 'Test1 A4_2_A8: C(1)=', C(1), ' C(2)=', C(2)

c     Test 2: A4_2_K8 - merge two A4 words to character
      KC = '--------'
      CALL A4 2 K8 (A, B, KC)
      WRITE (*, 110) 'Test2 A4_2_K8: KC=', KC

c     Test 3: A4_2_K4 - convert one A4 word to character
      KA = '----'
      CALL A4 2 K4 (A, KA, 0)
      WRITE (*, 120) 'Test3 A4_2_K4: KA=', KA

c     Test 4: K4_2_A4 - convert character to A4 word
      KA = 'ABCD'
      A = 0.0
      CALL K4 2 A4 (KA, A, 0)
      WRITE (*, 100) 'Test4 K4_2_A4: A=', A

c     Test 5: K4_2_K8 - merge two character words
      KA = 'EFGH'
      KB = 'IJKL'
      KC = '--------'
      CALL K4 2 K8 (KA, KB, KC)
      WRITE (*, 110) 'Test5 K4_2_K8: KC=', KC

c     Test 6: K4_2_A8 - merge two character words to A8
      KA = 'MNOP'
      KB = 'QRST'
      C(1) = 0.0
      C(2) = 0.0
      CALL K4 2 A8 (KA, KB, C)
      WRITE (*, 100) 'Test6 K4_2_A8: C(1)=', C(1), ' C(2)=', C(2)

c     Test 7: A8_2_K8 - convert A8 word to character
      CALL A8 2 K8 (C, KC, 0)
      WRITE (*, 110) 'Test7 A8_2_K8: KC=', KC

c     Test 8: K8_2_A8 - convert character to A8 word
      KC = 'ABCDEFGH'
      C(1) = 0.0
      C(2) = 0.0
      CALL K8 2 A8 (KC, C, 0)
      WRITE (*, 100) 'Test8 K8_2_A8: C(1)=', C(1), ' C(2)=', C(2)

c     Test 9: K4_2_K8 round-trip
      KA = 'ABCD'
      KB = 'EFGH'
      KC = '--------'
      CALL K4 2 K8 (KA, KB, KC)
      WRITE (*, 110) 'Test9a K4_2_K8 -> KC=', KC
      KA = '----'
      KB = '----'
      KC = '--------'
      CALL A8 2 K8 (C, KC, 0)
      WRITE (*, 110) 'Test9b round-trip -> KC=', KC

c     Test 10: NCPW = 8 (64-bit words)
      NCPW = 8
      A = 1.0
      B = 2.0
      C(1) = 0.0
      C(2) = 0.0
      CALL A4 2 A8 (A, B, C)
      WRITE (*, 100) 'Test10 NCPW=8: C(1)=', C(1)

 100  FORMAT (A, F20.8, A, F20.8)
 110  FORMAT (A, A8)
 120  FORMAT (A, A4)
      END
