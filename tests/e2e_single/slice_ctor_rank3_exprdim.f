C gap_slice_ctor_rank3_exprdim — rank>=3 array-constructor slice write on a
C local whose dim bounds are parsed EXPRESSIONS (compile-time constant):
C   INTEGER C(0:2*4+1, 0:2*4+1, 0:2*4+1);  C(1, 1:5, 2) = (/1,2,3,4,5/)
C Round-11 C-1: the round-10 gate rejected any dim whose upper bound is
C stored as an HIR expression (upper_expr), even when compile-time constant,
C falling to the generic loop that assigned the WHOLE constructor to each
C element (CPP_BUILD_FAIL).  gfortran prints 1 2 3 4 5.
      PROGRAM SLICE_CTOR_R3EXPR
      INTEGER C(0:2*4+1, 0:2*4+1, 0:2*4+1), I
      C = 0
      C(1, 1:5, 2) = (/1, 2, 3, 4, 5/)
      PRINT *, (C(1, I, 2), I = 1, 5)
      END
