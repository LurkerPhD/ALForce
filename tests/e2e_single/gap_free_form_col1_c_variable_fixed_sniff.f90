! gap_free_form_col1_c_variable_fixed_sniff
!
! Mechanism: a free-format .f90 whose statement opens in column 1 with an
! identifier that begins with `c` (here `ctol_loc = 1`) is classified as
! FIXED form by the content sniff `_is_fixed_format` in
! src/alforce/hir/source_normalization.py.  Its column-1 exclusion list is
! the C-keyword set plus the exact one-letter variable `c` (`c = ...`,
! `c(...)`, `c%...`, `c,`, `c::`, `c=>`); an identifier such as `ctol_loc`
! whose statement opens in column 1 is not covered, so the sniff returns
! True and the whole file is read with fixed-form column rules.
!
! Under those rules each later 4-space-indented statement has a non-blank
! column 6 (the first character of the statement), so it is appended to the
! previous statement as a continuation and its first six columns are
! dropped.  `    m_nlconstr = 0_C_INT` followed by
! `    nlconstr_sub_loc = 1` becomes `m_nlconstr = 0_C_INTconstr_sub_loc = 1`;
! the semantic solver then reports
!   E_UNBOUND: named literal kind 'C_INTconstr_sub_loc' is unbound or
!   non-constant
! and no .cpp is produced (bound-validation/bound-lowering abort).
!
! Source: PRIMA 023 c/cobyla_c.f90 — several statements open in column 1
! with `ctol_loc =`, `cstrv =`, `constr_sub =` (lines 134/156/198), which
! made the edd stem conversion fail with exactly this diagnostic.
!
! Fortran: PASS (the program prints 0, 1, 1 in every configuration)
! alforce: FAIL (E_UNBOUND named literal kind 'C_INTconstr_sub_loc')
module m
contains
subroutine s(n)
use, intrinsic :: iso_c_binding, only : C_INT
implicit none
integer, intent(in) :: n
integer(C_INT) :: m_nlconstr
integer :: nlconstr_sub_loc, ctol_loc
ctol_loc = 1
if (n > 0) then
    m_nlconstr = int(n, C_INT)
else
    m_nlconstr = 0_C_INT
    nlconstr_sub_loc = 1
end if
print *, m_nlconstr, nlconstr_sub_loc, ctol_loc
end subroutine s
end module m

program gap
use m
call s(0)
end program gap
