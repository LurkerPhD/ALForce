C gap_slice_1d_strided_array_rhs — 1-D STRIDED section write with an ARRAY
C rhs: A(1:9:2) = B (B a whole array of 5 elements) and the descending
C A(9:1:-2) = B.
C
C Fortran (gfortran -O2 / ifort -c, both 0 errors):
C   A(1:9:2) = B   with SIZE(B) == 5  →  A = 1 0 2 0 3 0 4 0 5
C   A(9:1:-2) = B                    →  A = 5 0 4 0 3 0 2 0 1
C   A shape mismatch (SIZE(B) /= 5) is a COMPILE error in Fortran
C   ("Different shape for array assignment ... (5 and 4)"), so this case
C   pins only the conforming shape.
C
C deepf2c (before this test): the strided-write guard in
C src/lowering/stmt_hir.py (_lower_strided_ctor_write_1d) matched an
C ARRAY-CONSTRUCTOR rhs only, so a whole-array rhs fell through to the
C loop path, which cannot shift a section — it emitted
C     for (_lv_st = 1; _lv_st <= 9; _lv_st += 2) a(_lv_st) = b;
C i.e. an ARRAY assigned to a single element.  That does not compile.
C Ground: the guard's docstring already claimed the runtime's strided
C writer "is correct for ascending AND descending steps"; it was simply
C never given this rhs.
      PROGRAM SLICE_1D_STRIDED_ARR
      INTEGER A(9), B(5), I
      DO I = 1, 5
        B(I) = I
      ENDDO

      A = 0
      A(1:9:2) = B
      WRITE(*,*) (A(I), I = 1, 9)

      A = 0
      A(9:1:-2) = B
      WRITE(*,*) (A(I), I = 1, 9)
      END
