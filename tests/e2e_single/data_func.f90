integer function func()
  implicit none
  integer :: x, arr(4)
  data x / 42 /
  data arr / 1, 2, 3, 4 /
  func = x + arr(2)
end function

program main
  implicit none
  integer :: func, result
  result = func()
  write(6,*) result
end program
