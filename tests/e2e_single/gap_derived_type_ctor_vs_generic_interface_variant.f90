! gap_derived_type_ctor_vs_generic_interface_variant.f90 — the generic still WINS
! when a specific IS applicable, so the constructor is a FALLBACK, not a
! replacement.
!
! The parent case (gap_derived_type_ctor_vs_generic_interface) pins only the
! fallback direction: `t(flag = 7)`, where the keyword `flag` names no dummy of
! the specific, must still be the structure constructor rather than an H008.
! The obvious over-fix for it is "a name that is a derived type is never
! resolved as a generic" — which is wrong: Fortran lets a generic interface
! carry the name of a derived type (F2018 19.3.4), and the generic is tried
! FIRST, the constructor used only when no specific is applicable.
!
! This variant separates the two rules, because here a specific IS applicable
! and they DISAGREE about the outcome.  `make_t`'s only dummy is named exactly
! like the component `a` and is OPTIONAL, so the actual of `t(a = 1)` binds it
! by keyword and selects the generic.  The function writes a marker value into
! `b` (the component the reference never mentions); the constructor would
! instead leave `b` at the type's own default 7.
!
!   generic-first  : `a= 1 b= -1`  — make_t ran, `b` is the marker
!   constructor    : `a= 1 b= 7`   — the keyword set `b` from the default
!
! Measured with gfortran: `a= 1 b= -1`.  Both readings pass the parent case,
! so only this file tells the over-fix from the rule.
!
! Fortran: PASS (prints `a= 1 b= -1`)

module gap_dtcvi_variant_mod
  implicit none
  private
  public :: t

  type :: t
     integer :: a = 0
     integer :: b = 7          ! left at the default by the constructor only
  end type t

  interface t
     module procedure make_t
  end interface

contains

  ! The dummy is named exactly like the component and is OPTIONAL, so this
  ! specific IS applicable to `t(a = 1)` — that is what makes this file
  ! discriminating rather than another constructor repro.
  function make_t(a) result(r)
    integer, intent(in), optional :: a
    type(t) :: r
    r%a = -1                  ! marker: overwritten below when `a` is present
    r%b = -1                  ! marker: ran ONLY if the generic was chosen
    if (present(a)) r%a = a
  end function make_t

end module gap_dtcvi_variant_mod

program gap_derived_type_ctor_vs_generic_interface_variant
  use gap_dtcvi_variant_mod
  implicit none

  type(t) :: v

  v = t(a = 1)

  print '(A,I0,A,I0)', 'a=', v%a, ' b=', v%b
  if (v%a /= 1 .or. v%b /= -1) then
    print '(A)', 'FAIL: the constructor preempted an applicable generic'
    stop 1
  end if
  print '(A)', 'GAP_DERIVED_TYPE_CTOR_VS_GENERIC_INTERFACE_VARIANT OK'

end program gap_derived_type_ctor_vs_generic_interface_variant
