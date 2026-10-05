! gap_block_construct_locals — Fortran BLOCK ... END BLOCK declares
! block-scoped local variables, but the parser treats a bare BLOCK as a
! regular statement and drops the inner declarations, so H007 reports the
! names unresolved (MYSTRAN LK1/L1A/LOADC.f03: HAS_STATIC_LOAD /
! STATSUB_REQ / RESOLVED_IDX / K inside BLOCK).
!
! Fortran:   PASS (prints 5 then PASS)
! alforce:   FAIL (H007: 'x' resolves to no symbol)
program gap_block_construct_locals
  implicit none
  integer :: i
  i = 1
  BLOCK
    integer :: x
    x = i + 4
    print *, x
  END BLOCK
  print *, 'PASS'
end program
