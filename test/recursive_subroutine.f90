! Recursive subroutine in F90 free format
module recurse_mod
  implicit none
contains

  recursive subroutine factorial_sub(n, result)
    integer, intent(in) :: n
    integer, intent(out) :: result
    if (n <= 1) then
      result = 1
    else
      integer :: tmp
      call factorial_sub(n-1, tmp)
      result = n * tmp
    endif
  end subroutine factorial_sub

  recursive integer function factorial_func(n) result(r)
    integer, intent(in) :: n
    if (n <= 1) then
      r = 1
    else
      r = n * factorial_func(n-1)
    endif
  end function factorial_func

end module recurse_mod

program test_recursive_f90
  use recurse_mod
  implicit none
  integer :: val

  call factorial_sub(5, val)
  write(6, '(i5)') val

  write(6, '(i5)') factorial_func(6)
end program test_recursive_f90
