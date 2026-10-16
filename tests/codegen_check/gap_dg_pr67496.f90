! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr67496.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘a’ was not declared in this scope
! ------------------------------------------------------------------------

! A file-scope derived-type definition is the program unit's SPECIFICATION
! part (F2018 R501/R1401 — a derived-type def is not a program unit, and
! R1400's program-stmt is optional), so both `struct a` and `struct b` must
! be emitted.  Red before the fix: the parser left them as top-level units,
! the HIR bridge's unit-kind map has no entry for a type block, and both
! were dropped — the generated C++ then named a type nothing declared.
! CHECK: HAS struct a {
! CHECK: HAS struct b {

! PR fortran/67496
! { dg-do compile }

  type :: a
  end type a
  type :: b
    type (a) :: j(1)
  end type b
  type(a) :: x
  type(b) :: y
  y = b((/x/))
end
