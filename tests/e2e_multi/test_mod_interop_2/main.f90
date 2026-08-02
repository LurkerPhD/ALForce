program test_mod_interop_3
  use math_mod2
  implicit none
  integer :: x, y, z
  x = 10
  y = 20
  call add(x, y)
  z = multiply(x, y)
  write(6, '(a,i3)') 'add:', x
  write(6, '(a,i3)') 'mul:', z
end program test_mod_interop_3
