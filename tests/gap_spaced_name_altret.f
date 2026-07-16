C Source: NASTRAN/mis/a82int.f (line 1) — subroutine name with spaces + alternate return
C Pattern: spaced_identifier — 'A8 2 INT' == 'A82INT'; combined with '*' alt return
C ifort:     OK (prints: OK, X=3)
C deepf2c:   FAIL (parse: Expected DELIMITER at line 9, col 28: '*')
      PROGRAM GAP_SPACED_NAME_ALTRET
      CALL A82INT (*100,1)
      PRINT *, "OK, done"
  100 STOP
      END
      SUBROUTINE A8 2 INT (*,N)
      INTEGER N
      N = N + 1
      PRINT *, 'OK, N=', N
      END
