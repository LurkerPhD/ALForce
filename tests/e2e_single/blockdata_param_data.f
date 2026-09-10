C BLOCK DATA initializing COMMON members from named constants (PARAMETER).
C
C   DATA I /K/, R /P/     -- standard Fortran: the DATA value is the named
C                            constant K / P, not a numeric literal.
C
C Regression for audit round-17 F-1: the BLOCK DATA value path had no
C branch for an identifier reference, so it fell through to a
C CppLiteral(str(node)) that rendered the Python repr of the HIR node into
C the generated C++ (`= HirVariable(...name='k')`).  The C++ then failed to
C compile while the conversion itself still reported 0 error(s) — a silent
C bad translation.  The BLOCK DATA path must turn the value into the
C constant's VALUE (the same text its file-scope definition carries); a
C symbol reference would not do, because the BLOCK DATA constructor runs
C before this translation unit's dynamic initialization.
C
C Expected gfortran output:
C            5
C    2.50000000
      BLOCK DATA BDPAR
      INTEGER I
      REAL R
      PARAMETER (K=5)
      REAL P
      PARAMETER (P=2.5)
      COMMON /CBPAR/ I, R
      DATA I /K/, R /P/
      END
      PROGRAM MAIN
      INTEGER I
      REAL R
      COMMON /CBPAR/ I, R
      PRINT *, I
      PRINT *, R
      END
