C     Minimal reproduction: a function's performance depends on its own ADDRESS.
C
C     Found 2026-09-11 while chasing a +16% MYSTRAN regression.  The SAVE →
C     function-local-static change added ~30 init guards to the hot element
C     routines, and the whole corpus moved by 16%.  perf stat said why that
C     could not be the cause: instructions were flat (+1.2%) while cycles rose
C     +21% and stalled-cycles-frontend rose 17x — so the work had not changed,
C     the *fetch* had.
C
C     netlib dgemv is the hot spot (23.5% -> 34.4% of cycles) and its machine
C     code is byte-identical between the two builds, but it sits at a different
C     address (mod 64 = 0 before, 16 after).  This program isolates that:
C     dhry_ is the same code every time; only its link address moves.
C
C     Reproduced as: exactly ONE of the four 64-byte phases is ~35% slower
C     (31.5% more cycles, stalled-cycles-frontend 17.7x, *identical*
C     instructions), and the effect repeats at that phase + 64.  WHICH phase
C     is bad depends on the function's own layout: for netlib dgemv it was
C     mod 64 in {16, 32}; for the loop below it is mod 64 == 48.  So this
C     program reports the curve instead of asserting a phase.
C     Confirmed fixed by -falign-functions=64 (all phases equal).
C
C     NOT an f2c issue — it is a code-layout effect that any large program can
C     hit, and it is the reason a codegen change with identical instruction
C     counts can still move wall time by double digits.
C
      SUBROUTINE DHRY(M, A, LDA, X, Y)
      IMPLICIT NONE
      INTEGER M, LDA
      DOUBLE PRECISION A(LDA,*), X(*), Y(*)
C
      INTEGER I, J
      DOUBLE PRECISION T
      DO 20 J = 1, M
          T = X(J)
          DO 10 I = 1, M
              Y(I) = Y(I) + T*A(I,J)
   10     CONTINUE
   20 CONTINUE
      RETURN
      END
