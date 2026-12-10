! Mixed-call audit: the external definition stays in Fortran. A rank-two
! section passed through the explicit interface must preserve element order
! and write back to the selected rows and columns.
program caller
  implicit none
  interface
    subroutine scale_section(x, dense)
      integer, contiguous, intent(inout) :: x(:,:)
      logical, intent(out) :: dense
    end subroutine
  end interface
  integer :: a(3,4) = reshape([1,2,3,4,5,6,7,8,9,10,11,12], [3,4])
  logical :: dense

  call scale_section(a(3:1:-1,2:4:2), dense)
  print *, dense, a
end program
