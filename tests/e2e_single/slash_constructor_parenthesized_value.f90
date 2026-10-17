! An ac-value in ``(/ ... /)`` (F2018 R769/R770) is an ``expr`` OR an
! ``ac-implied-do``.  The ``(/ ... /)`` spelling used to parse a
! parenthesized ac-value by consuming the '(' itself and then reading a
! SINGLE expression followed by ')', so the two groups that span more
! than one token both died with "Expected ')'" on the group's own comma
! and dropped the enclosing unit: a complex literal ``(re, im)`` and a
! group the expression continues, ``(a+b)*c``.  The ``[ ... ]`` spelling
! of the same production never had the defect, so both are compared here.
program slash_constructor_parenthesized_value
  implicit none
  complex :: z(2), w(2)
  integer :: b(3), c(3)

  z = (/ (1.0, 2.0), (3.0, 4.0) /)
  w = [ (1.0, 2.0), (3.0, 4.0) ]
  print '(4F6.1)', z(1), z(2)
  if (z(1) /= (1.0, 2.0)) stop 1
  if (z(2) /= (3.0, 4.0)) stop 2
  if (any(z /= w)) stop 3

  b = (/ (1 + 2)*3, 4, 5 /)
  c = [ (1 + 2)*3, 4, 5 ]
  print '(3I4)', b
  if (any(b /= [9, 4, 5])) stop 4
  if (any(b /= c)) stop 5
end program slash_constructor_parenthesized_value
