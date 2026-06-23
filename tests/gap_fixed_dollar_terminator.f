C gap_fixed_dollar_terminator.f
C Source: NASTRAN/mis/ascm03.f (line 4), ascm04.f, ascm05.f, amgt1b.f
C Pattern: Fixed-format Fortran with $ as statement terminator.
C          Preprocessor joins continuation lines but parser chokes
C          on wide columns beyond position 72.
C ifort:     OK
C deepf2c:   FAIL (parse: Expected DELIMITER at line N, col >100)
      PROGRAM DOL_TERM
      INTEGER A, B, C, D, E, F, G, H, I, J, K, L, M, N, O, P, Q, R, S, T$
     1, U, V, W, X, Y, Z$
      A = 1
      PRINT *, 'total vars OK'
      END
