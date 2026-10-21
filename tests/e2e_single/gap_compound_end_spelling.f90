! ------------------------------------------------------------------------
! Fortran lets the blank inside a two-word END keyword be omitted:
! ENDTYPE / ENDMODULE / ENDSUBROUTINE / ENDFUNCTION / ENDINTERFACE /
! ENDPROGRAM are the same statements as END TYPE / END MODULE / ...
! (the spellings gcc's own gfortran.dg sources use, and both reference
! compilers accept).
!
! A block closed with the blank-omitted spelling must close EXACTLY like
! the two-word one.  Before this case the compound word lexed as a plain
! IDENTIFIER (Fortran has no reserved words), so the block was never
! closed: the following derived-type declaration became a MEMBER of the
! one before it, and every later reference to it was left untyped (H008)
! or crashed type_mapping on a bare "TYPE" base.
! ------------------------------------------------------------------------
module shapes
  implicit none
  type :: point
    integer :: x
  endtype point
  type :: pair
    type(point) :: a, b
  endtype pair
contains
  subroutine show(v)
    type(point), intent(in) :: v
    print '(I0)', v%x
  endsubroutine show
endmodule shapes

program main
  use shapes
  implicit none
  interface
    integer function triple(n)
      integer, intent(in) :: n
    end function triple
  endinterface
  type(pair) :: q
  q%a%x = triple(2)
  q%b%x = triple(3)
  call show(q%a)
  call show(q%b)
  print '(I0)', q%a%x + q%b%x
endprogram main

integer function triple(n)
  integer, intent(in) :: n
  triple = 3 * n
endfunction triple
