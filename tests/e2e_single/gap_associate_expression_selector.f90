! An ASSOCIATE selector that is an EXPRESSION makes the associate name a NEW
! variable holding the expression's value (F2018 11.1.3): the value is
! evaluated once, and assigning to the name must not touch the operands.
program associate_expression_selector
  implicit none
  integer :: a, b
  real :: r(3)

  a = 3
  b = 4
  associate (sum => a + b)
     print *, sum
     if (sum /= 7) stop 1
  end associate
  if (a /= 3 .or. b /= 4) stop 2

  r = [1.0, 2.0, 3.0]
  associate (s => r(2) * 2.0)
     print *, s
     if (s /= 4.0) stop 3
  end associate
  if (any(r /= [1.0, 2.0, 3.0])) stop 4
end program associate_expression_selector
