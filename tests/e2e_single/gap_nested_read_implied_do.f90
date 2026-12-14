! Reduced from NJOY2016 matxsr.f90: unformatted READ with nested implied-DO
! inside an outer implied-DO previously emitted std::forward_as_tuple(f2c::ido(...)),
! binding rvalue references to destroyed temporary implied_do objects.
program nested_read_ido
  implicit none
  real :: a(12)
  integer :: ia(12), i, k
  a = 0.0
  ia = 0
  do i = 1, 2
     a(6*(i-1)+1) = real(10*i + 1)
     a(6*(i-1)+2) = real(10*i + 2)
     do k = 3, 6
        ia(6*(i-1)+k) = 100*i + k
     end do
  end do
  open(unit=17, status='scratch', form='unformatted')
  write(17) ((a(6*(i-1)+k), k=1,2), (ia(6*(i-1)+k), k=3,6), i=1,2)
  rewind(17)
  a = -1.0
  ia = -1
  read(17) ((a(6*(i-1)+k), k=1,2), (ia(6*(i-1)+k), k=3,6), i=1,2)
  close(17)
  if (abs(a(1) - 11.0) > 1.0e-5 .or. abs(a(8) - 22.0) > 1.0e-5) stop 1
  if (ia(3) /= 103 .or. ia(6) /= 106 .or. ia(9) /= 203 .or. ia(12) /= 206) stop 2
  print '(2F6.1, 4I5)', a(1), a(8), ia(3), ia(6), ia(9), ia(12)
end program nested_read_ido
