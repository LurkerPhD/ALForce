! ``.TRUE.``/``.FALSE.`` lex as OPERATOR tokens, but a body item of an
! ac-implied-do is an ``ac-value`` -- an ``expr`` -- so a logical
! literal constant is a perfectly legal one.  Enumerating the token
! KINDS a body item may start with (rather than asking where an
! expression can start) made ``(/ (.TRUE., i=1, n) /)`` an unparseable
! body item: the implied-do attempt aborted, the group was re-read as
! parenthesized expressions, and the control comma raised "Expected
! ')'" -- dropping the enclosing unit.
program implied_do_logical_literal_body_item
  implicit none
  integer :: i
  logical :: t(3), f(3)

  t = (/(.TRUE., i = 1, 3)/)
  f = [ (.FALSE., i = 1, 3) ]
  print '(3L2)', t
  print '(3L2)', f
end program implied_do_logical_literal_body_item
