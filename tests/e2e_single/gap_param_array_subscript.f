C     gap_param_array_subscript — PARAMETER array constant indexed in an
C     expression is emitted with runtime-array operator() syntax instead of a
C     C-style [] subscript.  Lowering emits the PARAMETER array as a
C     file-scope static bare C array (static f2c_i4 id[4] = {...}) but the
C     subscript path (expr_hir._use_cstyle_subscript) does not classify
C     PARAMETER arrays as bare C arrays, so ID(K) renders as id(k) → g++
C     build error:
C       error: 'id' cannot be used as a function
C
C     Source: MYSTRAN EMG/EMG4/QPLT1.f90
C     (INTEGER(LONG), PARAMETER :: ID(12) = (/3,4,5,9,.../)
C       ... PTE(ID(K),J) = DUM3(K)*DT(5,J)  ...  KE(ID(K),ID(L)) = ...)
C
C     Fortran:   PASS (prints the 4 gathered values)
C     alforce:   FAIL (C++ build — id(...) on native C array)
      PROGRAM GAP_PARAM_ARRAY_SUBSCRIPT
      IMPLICIT NONE
      INTEGER ID(4)
      INTEGER A(12,12)
      INTEGER I
      PARAMETER (ID = (/3, 4, 5, 9/))
      DO I = 1, 4
        A(ID(I), ID(I)) = I
      END DO
      WRITE(*, '(4I3)') A(3,3), A(4,4), A(5,5), A(9,9)
      END
