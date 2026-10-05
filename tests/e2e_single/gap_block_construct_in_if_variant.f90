! gap_block_construct_in_if_variant — discriminating variant: a Fortran
! BLOCK ... END BLOCK construct inside a DO-loop body.
!
! The root-cause fix for gap_block_construct_in_if makes the parser emit
! BLOCK as a single AST node (restoring parse_statement's one-statement →
! one-node contract) and expands it in the single AST→HIR body bridge, so
! BLOCK bodies survive from ANY construct body (IF, DO, SELECT, WHERE,
! FORALL).  A proxy fix that only patched the IF-body statement collector
! would still drop this DO-body BLOCK (empty DO body → RESULT= 0).
!
! Fortran:   PASS (prints RESULT= 3 — k is re-created per DO iteration)
! alforce:   PASS with the root-cause fix (DO body keeps its BLOCK content)
program gap_block_construct_in_if_variant
  implicit none
  integer :: res, i
  res = 0
  do i = 1, 2
    BLOCK
      integer :: k
      k = i
      res = res + k
    END BLOCK
  end do
  write(*,*) 'RESULT=', res
end program
