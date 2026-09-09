C gap_implicit_real8_kind — IMPLICIT REAL*8 (A-H, O-Z) must honor the *8 kind.
C The parser parsed the *KIND then DISCARDED it (rules mapped letters to bare
C "REAL"), so implicitly-typed variables were silently demoted to 4-byte
C f2c_real — a silent double→float precision change (audit round 9 F2).
C 0.1D0 + 0.2D0 is the discriminator: double prints 0.30000000000000004,
C single prints 0.300000012 — the diff gate catches the demotion.
      PROGRAM IMPLICIT_REAL8
      IMPLICIT REAL*8 (A-H, O-Z)
      X = 0.1D0
      Y = 0.2D0
      PRINT *, X + Y
      END
