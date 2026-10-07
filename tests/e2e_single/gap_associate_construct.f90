! ASSOCIATE (F2003 8.1.3) gives each selector a NAME that is a valid variable
! inside the block: `associate (r1 => a, r2 => b)` makes r1/r2 refer to the
! targets.  Here the names are not registered as symbols, so uses of them
! resolve to nothing (H007) — the block's statements are attributed to the
! parser's synthetic `implied_program` unit.  gfortran builds and runs it.
program gap_associate_construct
  implicit none
  real :: a = 3.0, b = 3.0
  logical :: eq
  associate (r1 => a, r2 => b)
    eq = (r1 == r2)
  end associate
  print '(L1)', eq
end program gap_associate_construct
