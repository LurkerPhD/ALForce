PROGRAM GAP_CHAR_ARRAY_ELEM_SUBSTR
! Substring slice of an element of a 2-D character array:
!   A(0,J)(1:8)
! alforce lowers the element reference to `a[i][j]` (operator[] on the
! fstring returns char) and then calls .substr(1,8) on that char -> C++
! build fails. Should be a substring of the whole element fstring.
   IMPLICIT NONE
   INTEGER I, J
   CHARACTER(16) :: A(0:25, 23)
   DO I = 0, 25
      DO J = 1, 23
         A(I,J) = ' '
      ENDDO
   ENDDO
   A(0,1) = 'BAR             '
   WRITE(*,*) A(0,1)(1:8)
END PROGRAM GAP_CHAR_ARRAY_ELEM_SUBSTR
