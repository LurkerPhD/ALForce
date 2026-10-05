! Converted subroutine: reads GRID(1,1) from the zero/negative-based module
! array.  alforce must lower each index with ITS OWN lower bound
! (grid[(1-0)*5 + (1-(-1))] = grid[7] → GRID(1,1)=101).  A fix that applies
! only the first dim's bound, or defaults every dim to 1, reads the wrong
! element → DIFF.
!   Fortran: R= 101, POSITIVE
subroutine sub
  use gap_variant_mod
  implicit none
  integer :: r
  r = grid(1, 1)
  print *, 'R=', r
  if (r == 101) then
    print *, 'POSITIVE'
  else
    print *, 'ZERO'
  end if
end subroutine sub
