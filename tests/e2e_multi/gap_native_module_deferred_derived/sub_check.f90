subroutine check(n)
  use mod_b, only: arr
  implicit none
  integer, intent(out) :: n
  n = size(arr)
end subroutine check
