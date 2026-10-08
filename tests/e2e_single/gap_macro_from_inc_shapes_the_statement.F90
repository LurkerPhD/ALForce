! A function-like macro from an INCLUDED .inc, expanded before parsing.
!
! `WRITE (6, *) PAIR(21)` is two output items after expansion (`21, 21`)
! and a single reference to an undeclared name before it, so the macro is
! load-bearing for the program's MEANING and not merely for its syntax.
! `TWICE(4)` is an expression the parser can only read once substituted.
#include "gap_macro_from_inc_shapes_the_statement.inc"

PROGRAM MACROINCSHAPE
  IMPLICIT NONE
  WRITE (6, *) PAIR(21)
  WRITE (6, *) TWICE(4)
END PROGRAM MACROINCSHAPE
