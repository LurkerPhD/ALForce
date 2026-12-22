program gap_int_section_real_mul
  implicit none
  integer :: a(3, 2)
  real :: z(2, 2), t
  a = reshape([3, 99, 5, 7, 99, 9], [3, 2])
  z = a(1:3:2, :) * 0.5
  t = sum(a(1:3:2, :) * 0.5)
  print *, z(1, 1), t
  if (z(1, 1) /= 1.5) stop 1
  if (t /= 12.0) stop 2
end program gap_int_section_real_mul
