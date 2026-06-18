C gap_spaced_name_altret.f — Minimal test: subroutine name with spaces + alternate return
C ifort compiles this; deepf2c fails with "Expected DELIMITER ... '*'"
C In Fortran, spaces in identifiers are insignificant: 'A82INT' == 'A8 2 INT'
      SUBROUTINE A8 2 INT (*,N)
      INTEGER N
      RETURN 1
      END
