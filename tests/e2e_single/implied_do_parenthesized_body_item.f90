! A body item of an ac-implied-do (F2018 R771/R772) is an ``ac-value``,
! i.e. an ``expr`` -- so it starts wherever an EXPRESSION can start.
! ``_parse_implied_do_body_item`` instead tried a nested implied-do at a
! '(' and, on failure, returned "not a body item" without ever falling
! back to a plain expression.  A group the surrounding expression
! continues (``(i+1)*2``) therefore aborted the whole implied-do, the
! ``(...)`` was re-read as parenthesized expressions, and the control
! comma raised "Expected ')'" -- dropping the enclosing unit.
program implied_do_parenthesized_body_item
  implicit none
  integer :: i
  integer :: b(6), c(3), d(4)

  b = [ ((i + 1)*2, i = 1, 6) ]
  c = (/ ((i*10), i = 1, 3) /)
  d = [ ( -(i)*(i + 1), i = 1, 4) ]

  print '(6I4)', b
  if (any(b /= [4, 6, 8, 10, 12, 14])) stop 1
  print '(3I4)', c
  if (any(c /= [10, 20, 30])) stop 2
  print '(4I5)', d
  if (any(d /= [-2, -6, -12, -20])) stop 3
end program implied_do_parenthesized_body_item
