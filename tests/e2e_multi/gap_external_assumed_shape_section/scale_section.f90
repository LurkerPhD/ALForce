subroutine scale_section(x, dense)
  implicit none
  integer, contiguous, intent(inout) :: x(:,:)
  logical, intent(out) :: dense

  dense = check_descriptor(x)
  x = x * 10
  x(1,2) = -x(1,2)
contains
  logical function check_descriptor(y)
    integer, intent(in) :: y(:,:)
    check_descriptor = is_contiguous(y)
  end function
end subroutine
