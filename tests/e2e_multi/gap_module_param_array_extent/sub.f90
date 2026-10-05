! gap_module_param_array_extent — a LOCAL automatic array whose explicit-shape
! extent references a USE ... ONLY imported module PARAMETER constant.
! alforce inlines the parameter in expression contexts (the DO loop bound
! becomes a literal) but NOT in the array-extent path, where it emits a mangled
! F2C_ABI_MODULE(...) reference with no matching extern declaration →
! BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/LK9/LINK9/MAXREQ_OGEL.f90
!   USE SCONTR, ONLY : METYPE
!   INTEGER(LONG) :: NREQ_EL(METYPE,0:15)
!   DO L=1,METYPE
! Prod cycle: MAXREQ_OGEL  Failure: BUILD_FAIL
!   MAXREQ_OGEL.cpp:29: error: '__scontr_MOD_metype' was not declared in this scope
!   (static f2c::arr<f2c_i4, 2> nreq_el(F2C_ABI_MODULE(scontr, metype), 15);)
subroutine fill
  use gap_par_extent_mod, only: n
  implicit none
  integer :: a(n)
  integer :: i
  do i = 1, n
    a(i) = i * 10
  enddo
  if (a(n) == 30) then
    write(6, '(a)') 'PASS'
  else
    write(6, '(a)') 'FAIL'
  endif
end subroutine fill
