! gap_derived_member_symbolic_bound — a derived-type array member whose upper
! bound is a PARAMETER symbol, not a literal.
!
!   type :: t
!     real :: a(1:n)      ! n is an INTEGER, PARAMETER
!   end type t
!
! `derived_type_member_to_cpp_member` (src/type_mapping.py) builds the member's
! extents only when BOTH bounds are numeric literals:
!
!     if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
!         extents.append(str(int(hi) - int(lo) + 1))
!
! `a(1:4)` therefore becomes `f2c_r4 a[4]`, but `a(1:n)` matches no branch,
! `extents` stays empty, and the member degrades to a SCALAR `f2c_r4 a` —
! while the use site still emits `v.a(i)`, which cannot compile.
!
! Fortran: PASS (prints sum=  10.0)
! deepf2c: FAIL (generated struct member is scalar; v.a(i) does not compile)
!
! F14 in docs/phase1_module_survey.md — the last open design item.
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
  do i = 1, n
    v%a(i) = real(i)
  end do
  write(6,'(A,F6.1)') 'sum=', sum(v%a)
end program gap_sym_bound
