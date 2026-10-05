      SUBROUTINE GAP_DUP_DECL (X)
C     Test: COMMON variable duplicated as local + common_ref in ENTRY
C     Extracted from: benchmarks/NASTRAN-95/source/mis/basglb.f
C
C     Trigger: INTEGER var appears both as COMMON member and with
C     a pure-local INTEGER variable in the same declaration, plus
C     multiple COMMON blocks and ENTRY points.
C
C     Generator adds var to "shared from parent" locals AND to
C     COMMON references, causing conflicting declarations.
C
C     Error: conflicting declaration 'f2c::common_ref<int> cstm'
C            vs previous 'f2c_integer cstm'
C     Category: #6 变量/函数名冲突 (~200 occurrences)
C
C     ifort/gfortran: OK
C     alforce:        FAIL (conflicting declaration)
C
      INTEGER CSTM, DUMMY
      COMMON /A / CSTM
      COMMON /B / NSYS
      CSTM = X
      DUMMY = 0
      PRINT *, 'CSTM=', CSTM
      RETURN
      ENTRY GAP_DUP_SUB (Y)
      CSTM = Y + 1
      DUMMY = 1
      PRINT *, 'CSTM=', CSTM
      RETURN
      END
