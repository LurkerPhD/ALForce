! gap_free_form_col1_c_variable_fixed_sniff_2
!
! Sibling instance of gap_free_form_col1_c_variable_fixed_sniff: the same
! content-sniff misclassification in src/alforce/hir/source_normalization.py
! burns a different construct and reports a different diagnostic, so a fix
! that only special-cases the letter-literal gluing of the first case must
! still repair this one.
!
! Mechanism (unchanged): the file's statement `cval = 2.0` opens in column 1
! with an identifier starting with `c`, which `_is_fixed_format`'s column-1
! exclusion list does not cover (it recognises only the exact one-letter
! variable `c` plus the C keywords).  The file is then read as FIXED form, so
! a later 4-space-indented statement (non-blank column 6) is swallowed as a
! continuation of its predecessor and loses its first six columns:
!
!     if (n > 0) then
!         arr(1) = 10.0
!         arr(2) = 20.0
!
! becomes `if (n > 0) thenr(1) = 10.0r(2) = 20.0` — `arr` is now a scalar
! applied to a subscript, and the semantic solver reports
!   E_TYPE: cannot apply array subscript to scalar variable
!   E_CONFLICT: cannot apply array subscript to scalar variable
! and no .cpp is produced.
!
! Source: PRIMA 023 fortran/cobyla/initialize.f90 — its column-1
! `chist = REALMAX` / `conhist = REALMAX` / `cval = REALMAX` statements make
! the file fixed-classified and the following `constr(1:m_lcon) = ...` and
! `x(j) = ...` continuations collapse; the stem failed conversion with this
! exact diagnostic pair.
!
! Fortran: PASS (prints 32002 in every configuration)
! alforce: FAIL (E_TYPE / E_CONFLICT cannot apply array subscript to scalar)
module m
implicit none
contains
subroutine s(n, out)
implicit none
integer, intent(in) :: n
integer, intent(out) :: out
real :: arr(3), cval
arr = 1.0
cval = 2.0
if (n > 0) then
    arr(1) = 10.0
    arr(2) = 20.0
else
    arr(3) = 30.0
end if
out = nint(sum(arr)) * 1000 + nint(cval)
end subroutine s
end module m

program gap
use m
implicit none
integer :: r
call s(0, r)
print '(i0)', r
end program gap
