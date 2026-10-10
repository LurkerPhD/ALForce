! gap_named_generic_same_as_specific — C2 (FINDINGS.md)
!
! A NAMED generic interface whose name equals its only specific's is legal
! Fortran.  The authority for "is this call a generic dispatch?" is the
! interface block's FORM, not the name's SHAPE.
!
! Current alforce: src/passes/expr_type_resolution.py (the block that reads
!   any(p.lower() != expr.name.lower() for p in iface)
! ) infers "is this a named generic" from the NAME SHAPE — a generic whose
! name matches its single specific is mistaken for a plain callable and
! typed as if it were the specific.
!
! Fortran: PASS (gfortran -std=f2018 -pedantic-errors, prints foo(41)=42)
! alforce: expected FAIL / DIFF
module gap_ngss_mod
  implicit none
  interface foo
     module procedure foo
  end interface
contains
  integer function foo(x)
    integer, intent(in) :: x
    foo = x + 1
  end function foo
end module gap_ngss_mod

program gap_named_generic_same_as_specific
  use gap_ngss_mod
  implicit none
  print '(A,I0)', 'foo(41)=', foo(41)
end program gap_named_generic_same_as_specific
