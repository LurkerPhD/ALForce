! Array operations (element-wise)
program test_array_ops
  implicit none
  integer :: i
  real :: a(5), b(5), c(5)
  logical :: mask(5)

  a = (/1.0, 2.0, 3.0, 4.0, 5.0/)
  b = (/10.0, 20.0, 30.0, 40.0, 50.0/)

  ! Element-wise addition
  c = a + b
  write(6, '(5f6.1)') c

  ! Element-wise subtraction
  c = b - a
  write(6, '(5f6.1)') c

  ! Element-wise multiplication
  c = a * b
  write(6, '(5f6.1)') c

  ! Element-wise division
  c = b / a
  write(6, '(5f6.1)') c

  ! Scalar + array
  c = a + 100.0
  write(6, '(5f6.1)') c

  ! Scalar * array
  c = a * 2.0
  write(6, '(5f6.1)') c

  ! Element-wise power
  c = a ** 2
  write(6, '(5f6.1)') c

  ! Comparison produces LOGICAL array
  mask = a > 2.5
  write(6, '(5l2)') mask

  ! Mixed operations
  c = a * b + 1.0
  write(6, '(5f6.1)') c

  ! Using array section in expression
  c(2:4) = a(2:4) + b(2:4)
  write(6, '(5f6.1)') c
end program test_array_ops
