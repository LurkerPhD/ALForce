C gap_select_case_inline_assign - SELECT CASE whose CASE bodies are
C single-line, semicolon-separated assignment statements
C (e.g. "CASE (1); I=1; J=1"). The lowering drops the statements inside
C the CASE bodies entirely, so the generated C++ switch has empty cases
C (case 1: break; case 2: break; ...) and the assigned variables keep
C their initial values. Downstream array indexing then uses stale values.
C
C Source: MYSTRAN EMG4/MITC_COVARIANT_STRAIN_DIRECT_INTERPOLATION.f90
C (SELECT CASE (ROW) with CASE (1); I=1; J=1 style bodies, used to index
C the B strain-displacement matrix - dropped I/J assignments corrupted
C the MITC4 shell element stiffness matrix).
C
C Fortran:   PASS (prints PASS, I/J match ROW)
C deepf2c:   FAIL (generated C++ switch cases are empty; I/J never
C            assigned, self-check prints FAIL and stops non-zero)
      PROGRAM GAP_SELECT_CASE_INLINE_ASSIGN
      IMPLICIT NONE
      INTEGER :: ROW, I, J
      DO ROW = 1, 6
        I = -1
        J = -1
        SELECT CASE (ROW)
          CASE (1); I=1; J=1
          CASE (2); I=2; J=2
          CASE (3); I=3; J=3
          CASE (4); I=4; J=4
          CASE (5); I=5; J=5
          CASE (6); I=6; J=6
          CASE DEFAULT; I=0; J=0
        END SELECT
        WRITE(*,*) ROW, I, J
        IF (I /= ROW .OR. J /= ROW) THEN
          PRINT *, 'FAIL'
          STOP 1
        ENDIF
      END DO
      PRINT *, 'PASS'
      END
