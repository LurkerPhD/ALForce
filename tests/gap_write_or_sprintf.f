      SUBROUTINE A4 2 A8 (A,B,C)
C
C     MERGES TWO A4 BCD WORDS (A AND B) TO ONE A8 BCD WORD (C)
C
      CHARACTER*4     KA,    KB
      CHARACTER*8     KC,    D
      REAL            A,     B
      REAL            C(2)
C

      WRITE (D,10) A,B
      READ (D,10) C(1),C(2)
 10   FORMAT (2A4)
 
      RETURN
      
      ENTRY A4 2 K8 (A,B,KC)
      WRITE (KC,10) A,B
      RETURN
      
      END


      program test_write_type_mismatch
        character*4 a, b
        character*8 c
        a = 'ABCD'
        b = 'EFGH'
        call A4 2 K8 (a, b, c)
        print *, 'Merged A4 words into A8 word: ', c
      end program test_write_type_mismatch
