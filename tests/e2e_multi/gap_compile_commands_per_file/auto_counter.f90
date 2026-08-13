subroutine auto_counter()
  implicit none
  integer :: n
  n = n + 1
  write(*, '(a,i0)') 'auto=', n
end subroutine auto_counter
