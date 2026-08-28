PROGRAM GAP_CHAR_ARRAY_ELEM_SUBSTR_VARIANT
! Discriminating variant for gap_char_array_elem_substr: a character array
! element substring A(i,j)(lo:hi) must lower through operator() for any
! multi-dim rank (the runtime arr<T,N> only exposes operator() for N >= 2;
! a chained [] would subscript the fstring ELEMENT type and fail to
! compile).  The 3-D read below fails any proxy fix that special-cases only
! the 2-D shape of the original test; the 1-D read guards the flat []
! element-substring path, which must keep rendering arr[i-1].
   IMPLICIT NONE
   INTEGER I, J, K
   CHARACTER(16) :: A1(3)
   CHARACTER(16) :: A3(0:2, 0:2, 0:2)
   DO I = 1, 3
      A1(I) = ' '
   ENDDO
   DO I = 0, 2
      DO J = 0, 2
         DO K = 0, 2
            A3(I, J, K) = ' '
         ENDDO
      ENDDO
   ENDDO
   A1(2) = 'TWO             '
   A3(1, 2, 0) = 'THREE           '
   WRITE(*,*) A1(2)(1:3)
   WRITE(*,*) A3(1, 2, 0)(1:3)
END PROGRAM GAP_CHAR_ARRAY_ELEM_SUBSTR_VARIANT
