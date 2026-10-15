! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr88116_2.f90
! Red: CONVERT_FAIL -- cluster parse-rejected-fallback
! Root cause (triage): the parser rejects the source and a fallback stub
! is emitted (E040: no HIR units)
! ------------------------------------------------------------------------

! { dg-do run }
program p
  real :: a(2) = [real :: 1, [integer :: (real(k), k=2,1), 2]]
  real :: b(1) = [real :: [integer :: (dble(k), k=1,0), 2]]
  if (a(1) /= 1. .or. a(2) /= 2. .or. b(1) /= 2.) stop 1
end

