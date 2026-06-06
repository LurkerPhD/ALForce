! WHERE construct for masked array operations
program test_where
  implicit none
  real :: a(6), b(6), c(6)
  integer :: i

  a = (/-2.0, -1.0, 0.0, 1.0, 2.0, 3.0/)
  b = (/10.0, 20.0, 30.0, 40.0, 50.0, 60.0/)

  ! WHERE statement (single assignment)
  where (a > 0) a = log(a)
  write(6, '(6f6.2)') a

  ! Reset
  a = (/-2.0, -1.0, 0.0, 1.0, 2.0, 3.0/)

  ! WHERE construct with ELSEWHERE
  where (a > 0)
    b = a ** 2
    c = 1.0 / a
  elsewhere (a < 0)
    b = -a
    c = -1.0
  elsewhere
    b = 0.0
    c = 0.0
  end where

  write(6, '(6f6.1)') b
  write(6, '(6f6.1)') c

  ! Nested WHERE (WHERE inside ELSEWHERE)
  a = (/-2.0, -1.0, 0.0, 1.0, 2.0, 3.0/)
  where (a >= 0)
    where (a > 1)
      a = a * 10
    elsewhere
      a = a * 2
    end where
  elsewhere
    a = -a
  end where
  write(6, '(6f6.1)') a
end program test_where
