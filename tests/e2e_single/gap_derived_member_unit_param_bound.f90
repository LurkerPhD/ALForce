! gap_derived_member_unit_param_bound — a derived-type array member whose upper
! bound is a PARAMETER declared in the SAME program unit, not in a module.
!
!   program p
!     integer, parameter :: n = 4
!     type :: t
!       real :: a(1:n)
!     end type t
!
! Sibling of gap_derived_member_symbolic_bound, which covers the module-scope
! PARAMETER and passes.  The two differ only in WHERE the constant is
! declared, and the bound fold resolves the bound by NAME through the symbol
! table — so the fold's reach is exactly what this case measures.
!
! Before the fix the bound did not fold here and the member was emitted into
! the header as raw symbolic text:
!
!     struct t {
!         f2c_r4 a[n];      // 'n' is not declared at header scope
!     };
!
! The struct is emitted into a .h, while `n` is only defined inside the
! generated function body — so the header cannot compile.  Module-scope
! PARAMETERs fold because they live in the global scope; a unit-local
! PARAMETER is not registered in the symbol table when this pass runs
! (TypeDeclPass is pass 14, param-collect is pass 33), so it must be resolved
! from the unit's own HIR declarations.
!
! Fortran: PASS
! alforce: FAIL before the fix ('n' was not declared in this scope)
module gap_unit_param_mod
  implicit none
  type :: box
    real :: pad(1:2)
  end type box
end module gap_unit_param_mod

program gap_unit_param
  use gap_unit_param_mod
  implicit none
  integer, parameter :: n = 4
  type :: t
    real :: a(1:n)
  end type t
  type(t) :: v
  type(box) :: b
  integer :: i
  real :: total
  do i = 1, n
    v%a(i) = real(i)
  end do
  total = 0.0
  do i = 1, n
    total = total + v%a(i)
  end do
  b%pad(1) = total
  b%pad(2) = 0.0
  write(6,'(A,F6.1)') 'sum=', b%pad(1)
end program gap_unit_param
