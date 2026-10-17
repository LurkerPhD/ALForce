! ------------------------------------------------------------------------
! Mechanism: the implied-DO control variable of an array constructor is a
! variable of the scoping unit (F2018 7.4.4.1.6) and is implicitly typed
! when nothing declares it.  A declaration INITIALIZER is a reference
! position like any other expression, but ImplicitResolverPass walked only
! the declaration's type-spec parts, so the name got no symbol at all and
! the unit was rejected before lowering (H007).
!
! gfortran.dg/array_constructor_16.f90 and .../array_initializer_2.f90
! both reach alforce as this shape.
! ------------------------------------------------------------------------
program main
  integer, parameter :: jmin(1:10) = (/ (i, i = 1, 10) /)
  integer :: a(10)
  a = jmin * 2
  print *, a(1), a(5), a(10)
end program main
