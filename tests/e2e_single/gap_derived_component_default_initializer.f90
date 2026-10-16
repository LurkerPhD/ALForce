! A derived type's component default initializer (F2018 R742
! ``component-init``) is a CONSTANT EXPRESSION, not only a bare literal.
!
! Red before the fix: the member mapping in ``src/type_mapping.py`` rendered an
! initializer only for a ``Literal`` or an all-literal ``ArrayConstructor``,
! so every other form was DROPPED from the emitted struct field and the
! component was default-constructed instead of holding its declared value
! (``integer :: neg = -1`` became ``f2c_i4 neg;`` — a wrong value, not a
! fallback; Compiler Invariant 8).
!
! Each form below is one shape the one constant-expression authority
! (``src/param_expr.resolve_hir_param_expr``) has to answer:
!   * a unary sign             ``neg     = -1``
!   * a constant binary op     ``expr    = 2*3 + 1``
!   * a unit-local PARAMETER   ``local   = k``
!   * a USE-imported PARAMETER ``use_mod = mk``
!   * ``//`` concatenation     ``concat  = 'ab'//'cd'``
!   * a structure constructor  ``nest    = inner(11)``
module gap_dt_init_mod
  implicit none
  integer, parameter :: mk = 5

  type :: inner
     integer :: v = 7
  end type inner
end module gap_dt_init_mod

program gap_derived_component_default_initializer
  use gap_dt_init_mod, only: mk, inner
  implicit none
  integer, parameter :: k = 3
  type :: t
     integer :: neg = -1
     integer :: expr = 2*3 + 1
     integer :: local = k
     integer :: use_mod = mk
     character(len=4) :: concat = 'ab'//'cd'
     type(inner) :: nest = inner(11)
  end type t
  type(t) :: x
  print '(i0,1x,i0,1x,i0,1x,i0,1x,i0)', x%neg, x%expr, x%local, x%use_mod, &
       x%nest%v
  print '(a)', x%concat
end program gap_derived_component_default_initializer
