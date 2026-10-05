      PROGRAM GAP_KEYWORD_INT_ARRAY
C     Test: Fortran INT array → C++ keyword collision
C     Extracted from: benchmarks/NASTRAN-95/source/mis/algap.f
C
C     In Fortran, INT can be a variable/array name.
C     In C++, int is a reserved keyword. _safe_ident() should
C     rename it to int_ but currently fails for array accesses.
C
C     Error: expected primary-expression before 'int'
C     Category: #3 语法错误（控制流转换）
C
C     ifort/gfortran: OK
C     alforce:        FAIL (keyword collision)
C
      INTEGER INT(3), J
      INT(1) = 10
      INT(2) = 20
      INT(3) = 30
      J = INT(2)
      PRINT *, 'INT(2)=', J
      END
