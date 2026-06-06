! Array constructors
program test_array_constructor
  implicit none

  ! Simple constructor
  integer :: a(5)
  a = (/1, 2, 3, 4, 5/)
  write(6, '(5i3)') a

  ! Constructor with implied-DO
  integer :: b(5)
  b = (/(i, i=5, 9)/)
  write(6, '(5i3)') b

  ! Nested implied-DO
  integer :: c(6)
  c = (/((i+j, i=1,2), j=1,3)/)
  write(6, '(6i3)') c

  ! Real constructor
  real :: r(4)
  r = (/1.5, 2.5, 3.5, 4.5/)
  write(6, '(4f5.1)') r

  ! Constructor with expressions
  real :: s(3)
  s = (/sqrt(4.0), 2.0**3, abs(-7.0)/)
  write(6, '(3f8.2)') s

  ! 2D array via RESHAPE
  integer :: mat(2, 3)
  mat = reshape((/1, 2, 3, 4, 5, 6/), (/2, 3/))
  write(6, '(3i3)') (mat(1,j), j=1,3)
  write(6, '(3i3)') (mat(2,j), j=1,3)

  ! Character array constructor
  character(len=1) :: chars(3)
  chars = (/'a', 'b', 'c'/)
  write(6, '(3a2)') chars
end program test_array_constructor
