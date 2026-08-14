program main
  implicit none
  integer :: i
  i = 0
check:DO
    i = i + 1
    if (i >= 3) exit check
  ENDDO check
  print '(i0)', i
end program main
