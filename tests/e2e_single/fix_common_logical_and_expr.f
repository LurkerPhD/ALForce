      PROGRAM TEST
C
C     Minimal test for common_ref<f2c_logical> && f2c_logical expression.
C
C     Issue: When a LOGICAL variable inside a COMMON block is used in
C     an .AND. or .OR. expression with another LOGICAL expression (e.g.,
C     from a comparison cast to LOGICAL, or from .NOT. of another LOGICAL),
C     the generated C++ code produces an ambiguous overload for operator&&
C     or operator|| between common_ref<f2c_logical> and f2c_logical.
C
C     Source: benchmarks/NASTRAN-95/source/mis/cf1fbs.f / cfeer4.f
C     Fix: src/runtime/common.h — add operator&&(common_ref<f2c_logical>, f2c_logical)
C                              — add operator||(common_ref<f2c_logical>, f2c_logical)
C
      COMMON /QPRFLG/ QPR, DPMACH
      LOGICAL QPR, DPMACH
      INTEGER JUNK
C
      JUNK = 0
      QPR = .TRUE.
      DPMACH = .TRUE.
C
C     Pattern 1: common_ref && LOGICAL(constructor)
C     Generates: if ((qpr && f2c_logical(junk == 0)))
      IF (QPR .AND. (JUNK .EQ. 0)) THEN
        PRINT *, 'PASS-AND-CONSTR'
      ELSE
        PRINT *, 'FAIL-AND-CONSTR'
      END IF
C
C     Pattern 2: common_ref && LOGICAL(.NOT.)
C     Generates: if ((qpr && !(dpmach)))
      IF (QPR .AND. .NOT. DPMACH) THEN
        PRINT *, 'FAIL-AND-NOT'
      ELSE
        PRINT *, 'PASS-AND-NOT'
      END IF
C
C     Pattern 3: common_ref || LOGICAL(constructor)
      IF (QPR .OR. (JUNK .NE. 0)) THEN
        PRINT *, 'PASS-OR-CONSTR'
      ELSE
        PRINT *, 'FAIL-OR-CONSTR'
      END IF
C
C     Pattern 4: common_ref || LOGICAL(.NOT.)
      IF (QPR .OR. DPMACH) THEN
        PRINT *, 'PASS-OR-DIRECT'
      ELSE
        PRINT *, 'FAIL-OR-DIRECT'
      END IF
C
C     Pattern 5: LOGICAL(constructor) && common_ref (reverse order)
      IF ((JUNK .EQ. 0) .AND. QPR) THEN
        PRINT *, 'PASS-CONSTR-AND'
      ELSE
        PRINT *, 'FAIL-CONSTR-AND'
      END IF
C
      END
