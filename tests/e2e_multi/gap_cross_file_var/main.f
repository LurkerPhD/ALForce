C gap_cross_file_var — cross-file variable name collision
C Source: NASTRAN/mis/alg11.f (SOLID), NASTRAN/mis/alg11.f (PLOAD)
C
C Pattern 1: local DIMENSION array SOLID(5) collides with
C            SUBROUTINE SOLID defined in subs.f → "not declared"
C Pattern 2: local variable PLOAD assigned; GOTO jumps over
C            first assignment. PLOAD collides with SUBROUTINE PLOAD
C            in subs.f → inline declaration, GOTO crosses init.
C
C ifort:     OK
C alforce:   FAIL (build: 'solid' not declared / GOTO crosses init)
      SUBROUTINE TEST_CROSS_VAR
      DIMENSION SOLID(5)
      DO 100 I = 1, 5
      SOLID(I) = REAL(I) * 10.0
  100 CONTINUE
      PRINT *, 'SOLID(3)=', SOLID(3)

C Pattern 2: GOTO crosses PLOAD assignment
      I = 1
      IF (I .EQ. 1) GO TO 200
      PLOAD = 123.0
      PRINT *, 'PLOAD=', PLOAD
  200 CONTINUE
      PLOAD = 456.0
      PRINT *, 'PLOAD=', PLOAD
      RETURN
      END
