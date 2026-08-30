      PROGRAM MAIN
C
C     Implicit-interface CALL to CALLEE with an extra CHARACTER actual
C     (X) shifted into INTEGER dummy C's position.  Extracted from
C     MYSTRAN WRITE_ELEM_STRAINS.f90:
C        CALL WRITE_ROD(ISUBCASE, NUM, FILL(1:1), FILL(1:16), ITABLE,
C                       TITLEI, STITLEI, LABELI, ...)
C     The extra FILL(1:16) actual (INTEGER dummy ITABLE's position)
C     shifts every later actual by one.
C
C     deepf2c classifies each actual against the callee's dummy
C     declaration by position (the callee IS defined in the conversion,
C     so the implicit-interface fallback is bypassed): the misaligned
C     CHARACTER actuals X and E lose their hidden length slots.  The
C     generated call passes 6 value args + 2 hidden lengths while the
C     callee signature declares 5 value args + 3 hidden lengths, so the
C     last value arg (E) collides with a f2c_len parameter and the C++
C     build fails.
C
      INTEGER A, C
      CHARACTER*1 B
      CHARACTER*8 X, D, E
      A = 1
      C = 2
      B = 'B'
      X = 'XXXXXXXX'
      D = 'DDDDDDDD'
      E = 'EEEEEEEE'
      CALL CALLEE(A, B, X, C, D, E)
      END
