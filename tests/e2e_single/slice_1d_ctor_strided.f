C gap_slice_1d_ctor_strided — 1-D STRIDED section write with ARRAY-CONSTRUCTOR
C RHS: A(1:9:2)=(/1,2,3,4,5/) and A(9:1:-2)=(/11,12,13,14,15/).
C Round-13 R13-D2: round-12 F3 fixed only the scalar-RHS strided write; a
C ctor RHS went through the runtime 1-D slice(range), which IGNORES step and
C writes contiguously (and writes nothing for a descending step).
      PROGRAM SLICE_1D_CTOR_STRIDED
      INTEGER A(9), I
      A = 0
      A(1:9:2) = (/1, 2, 3, 4, 5/)
      WRITE(*,*) (A(I), I = 1, 9)
      A = 0
      A(9:1:-2) = (/11, 12, 13, 14, 15/)
      WRITE(*,*) (A(I), I = 1, 9)
      END
