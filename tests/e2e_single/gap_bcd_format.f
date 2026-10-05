C     Test: Fortran A (alphabetic) format with REAL values (BCD)
C     Extracted from: benchmarks/NASTRAN-95/source/mis/a42a8.f
C
C     Fortran A format treats REAL*4 bytes as characters.
C     Bug: alforce's sprintf_builder passed float to %s format,
C     causing snprintf to interpret the float as const char* -> SIGSEGV.
C
C     Fixed in src/runtime/write.h: sprintf_builder::operator,<T>
C     now detects %Ns spec for arithmetic types and copies raw bytes.
C
      SUBROUTINE BCD_ITOA (A, B, C)
      REAL A, B
      REAL C(2)
      CHARACTER*8 D
      WRITE (D,10) A, B
      READ  (D,10) C(1), C(2)
 10   FORMAT (2A4)
      RETURN
      END

      SUBROUTINE BCD_CTOA (KC, C)
      CHARACTER*8 KC
      REAL C(2)
      READ (KC,10) C(1), C(2)
 10   FORMAT (2A4)
      RETURN
      END

      SUBROUTINE BCD_ATOC (C, KC)
      REAL C(2)
      CHARACTER*8 KC
      WRITE (KC,10) C(1), C(2)
 10   FORMAT (2A4)
      RETURN
      END

      SUBROUTINE BCD_FPTOK (A, KA)
      REAL A
      CHARACTER*4 KA
      WRITE (KA,10) A
 10   FORMAT (A4)
      RETURN
      END

      SUBROUTINE BCD_KTOFP (KA, A)
      CHARACTER*4 KA
      REAL A
      READ (KA,10) A
 10   FORMAT (A4)
      RETURN
      END

      PROGRAM PROG
      REAL A, B, C(2), D(2)
      CHARACTER*4 KA
      CHARACTER*8 KC
C
      A = 1.0
      B = 2.0
      CALL BCD_ITOA (A, B, C)
      WRITE (6,*) 'Test1 A=', A, ' B=', B,
     $   ' C1=', C(1), ' C2=', C(2)
C
      A = 3.0
      CALL BCD_FPTOK (A, KA)
      CALL BCD_KTOFP (KA, D(1))
      WRITE (6,*) 'Test2 A=', A, ' KA=', KA, ' D=', D(1)
C
      A = 4.0
      B = 5.0
      C(1) = 0.0
      C(2) = 0.0
      CALL BCD_ATOC (C, KC)
      CALL BCD_CTOA (KC, D)
      WRITE (6,*) 'Test3 C1=', C(1), ' C2=', C(2),
     $   ' D1=', D(1), ' D2=', D(2)
C
      END
