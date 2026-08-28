PROGRAM GAP_CHAR_ARRAY_DECL_MAX_DIM_VARIANT
! Discriminating variant for dimension-bound expressions: a proxy fix
! that special-cases MAX as an upper bound would pass the base test but
! fail here — the MIN intrinsic and an expression LOWER bound (B(4:25))
! exercise the same parsed-expression path through different forms.
   IMPLICIT NONE
   INTEGER I, J
   CHARACTER(8) :: A(MIN(2*2+6,25), 10)
   CHARACTER(8) :: B(MAX(2,4):MAX(2*2+6,25), 3)
   DO I = 1, MIN(2*2+6,25)
      DO J = 1, 10
         A(I,J) = ' '
      ENDDO
   ENDDO
   A(1,1) = 'VAR     '
   B(4,1) = 'BOUND   '
   WRITE(*,*) A(1,1)
   WRITE(*,*) B(4,1)
END PROGRAM GAP_CHAR_ARRAY_DECL_MAX_DIM_VARIANT
