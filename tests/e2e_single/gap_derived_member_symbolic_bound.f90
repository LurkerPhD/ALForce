! gap_derived_member_symbolic_bound — a derived-type array member whose upper
! bound is a PARAMETER symbol, not a literal.
!
!   type :: t
!     real :: a(1:n)      ! n is an INTEGER, PARAMETER
!   end type t
!
! `derived_type_member_to_cpp_member` (src/type_mapping.py) built the member's
! extents only when BOTH bounds were numeric literals:
!
!     if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
!         extents.append(str(int(hi) - int(lo) + 1))
!
! `a(1:4)` therefore became `f2c_r4 a[4]`, but `a(1:n)` matched no branch,
! `extents` stayed empty, and the member degraded to a SCALAR `f2c_r4 a` —
! while the use site still indexed it as an array.
!
! The fix folds the bound through the caller's symbol table (TypeDeclPass),
! so the member keeps its shape.  This case checks the SHAPE (element writes
! and reads at both ends), not array-valued intrinsics — passing a whole
! struct-member array to f2c::sum is a separate lowering gap.
!
! Fortran: PASS
! alforce: FAIL before the fix (scalar member; v%a(i) does not compile)
!
! F14 in docs/phase1_module_survey.md.
module gap_sym_bound_mod
  implicit none
  integer, parameter :: n = 4
  type :: t
    real :: a(1:n)
  end type t
end module gap_sym_bound_mod

program gap_sym_bound
  use gap_sym_bound_mod
  implicit none
  type(t) :: v
  integer :: i
  real :: total
  do i = 1, n
    v%a(i) = real(i)
  end do
  total = 0.0
  do i = 1, n
    total = total + v%a(i)
  end do
  write(6,'(A,F6.1)') 'sum=', total
end program gap_sym_bound
