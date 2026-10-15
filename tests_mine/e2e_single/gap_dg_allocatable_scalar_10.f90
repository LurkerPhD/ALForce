! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / allocatable_scalar_10.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘t’ was not declared in this scope; did you mean ‘tm’?
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR 42647: Missed initialization/dealloc of allocatable scalar DT with allocatable component
!
! Contributed by Tobias Burnus <burnus@gcc.gnu.org>

type t
 integer, allocatable :: p
end type t
type(t), allocatable :: a

deallocate(a,stat=istat)
if (istat == 0) STOP 1
end 
