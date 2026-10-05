! gap_block_construct_in_if — a Fortran BLOCK ... END BLOCK construct that
! appears inside an IF-THEN block body loses ALL of its content (block-local
! declarations AND statements) during conversion: the generated C++ keeps the
! enclosing IF but with an empty body, so side effects performed inside the
! BLOCK silently disappear.
!
! Reproduces MYSTRAN LK1/L1A/LOADC.f03: the BUCKLING branch wraps the
! STATSUB(PRELOAD) resolution logic in `BLOCK ... END BLOCK` inside
! `IF (SOL_NAME == 'BUCKLING') THEN ... ENDIF`; the generated LOADC.cpp
! drops the whole BLOCK, so EIG_PARAMS(:)%STATSUB_REF is never set and
! SOL 105 buckling eigenvalues come out wrong (105_two_statsubs.bdf, 21 diffs).
!
! Fortran:   PASS (prints RESULT= 15 — the DO loop inside the BLOCK runs)
! alforce:   FAIL (generates `if (res == 0) { }` — empty IF body, RESULT= 0)
program gap_block_construct_in_if
  implicit none
  integer :: res
  res = 0
  if (res == 0) then
    BLOCK
      integer :: k
      do k = 1, 5
        res = res + k
      end do
    END BLOCK
  end if
  write(*,*) 'RESULT=', res
end program
