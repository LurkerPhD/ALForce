C gap_slice_ctor_rank3_parambound — rank>=3 array-constructor slice write on
C a local bounded by a PARAMETER expression:  PARAMETER (NP1=9);
C INTEGER C(0:NP1+1, 0:NP1+1, 0:NP1+1);  C(1, 1:5, 2) = (/1,2,3,4,5/)
C Round-11 C-1: same class as slice_ctor_rank3_exprdim but via the realistic
C named-parameter form.  gfortran prints 1 2 3 4 5.
      PROGRAM SLICE_CTOR_R3PARAM
      PARAMETER (NP1 = 9)
      INTEGER C(0:NP1+1, 0:NP1+1, 0:NP1+1), I
      C = 0
      C(1, 1:5, 2) = (/1, 2, 3, 4, 5/)
      PRINT *, (C(1, I, 2), I = 1, 5)
      END
