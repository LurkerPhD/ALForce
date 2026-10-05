PROGRAM GAP_CHAR_ARRAY_DECL_MAX_DIM
! Character array declared with a MAX() intrinsic inside a dimension bound:
!   CHARACTER(16) :: A(0:MAX(2*2+6,25), 23)
! alforce lowers the shape expression to a bare `max(...)` call (not
! f2c::max_double) with unbalanced parentheses and the second MAX arg
! misplaced as the second dimension -> C++ build fails.
   IMPLICIT NONE
   INTEGER I, J
   CHARACTER(16) :: A(0:MAX(2*2+6,25), 23)
   DO I = 0, MAX(2*2+6,25)
      DO J = 1, 23
         A(I,J) = ' '
      ENDDO
   ENDDO
   A(0,1) = 'BAR             '
   WRITE(*,*) A(0,1)
END PROGRAM GAP_CHAR_ARRAY_DECL_MAX_DIM
