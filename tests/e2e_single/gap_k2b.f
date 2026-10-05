C gap_wh_k2b.f — Source: benchmarks/NASTRAN-95/source/mds/k2b.f
C Prod cycle: k2b  Failure: BUILD_FAIL
C
C Root cause: ENTRY has CHARACTER*1 array param K, but codegen emits
C 'auto k = [&](...) {...}' lambda inside the ENTRY body, which
C conflicts with the local variable 'f2c::fstring<1>* k' from the
C CHARACTER*1 param, causing:
C   error: conflicting declaration 'auto k'
C   note: previous declaration as 'f2c::fstring<1>* k'
C
C Fortran:   OK (compile & run)
C alforce:   FAIL (C++ build error — name conflict)
      SUBROUTINE CONV(CHARS, WORDS, N)
      CHARACTER*1 CHARS(1)
      INTEGER WORDS(1)
      INTEGER I, N
      I = 1
   10 WORDS(I) = ICHAR(CHARS(I))
      I = I + 1
      IF (I .LE. N) GO TO 10
      RETURN

      ENTRY RECONV(WORDS, CHARS, N)
C     Reverse: convert integers back to chars
      I = 1
   20 CHARS(I) = CHAR(WORDS(I))
      I = I + 1
      IF (I .LE. N) GO TO 20
      RETURN
      END

      PROGRAM MAIN
      CHARACTER*1 C(3)
      INTEGER W(3)
      C(1) = 'A'
      C(2) = 'B'
      C(3) = 'C'
      CALL CONV(C, W, 3)
      WRITE(6,*) W(1), W(2), W(3)
      CALL RECONV(W, C, 3)
      WRITE(6,*) C(1), C(2), C(3)
      END
