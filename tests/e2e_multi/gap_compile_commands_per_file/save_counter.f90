subroutine save_counter()
  implicit none
  integer :: n
  n = n + 1
  write(*, '(a,i0)') 'save=', n
end subroutine save_counter
