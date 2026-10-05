C gap_cross_file_var — cross-file function definitions
C These subroutines trigger the name collision: when another file
C uses SOLID/PLOAD as local variables, the generator skips their
C declarations because they appear in _known_subroutines.
C
C ifort:     OK (both compiles and runs)
C alforce:   FAIL (variable not declared / GOTO crosses init)

      SUBROUTINE SOLID(A, B, C)
      REAL A, B, C
      PRINT *, 'SOLID called:', A, B, C
      END

      SUBROUTINE PLOAD(X)
      REAL X
      PRINT *, 'PLOAD called:', X
      END
