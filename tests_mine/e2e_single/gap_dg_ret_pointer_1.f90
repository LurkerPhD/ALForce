! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / ret_pointer_1.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘r’ was not declared in this scope
! ------------------------------------------------------------------------

! { dg-do run }
! Test functions returning array pointers
program ret_pointer_1
  integer, pointer, dimension(:) :: a
  integer, target, dimension(2) :: b
  integer, pointer, dimension (:) :: p

  a => NULL()
  a => foo()
  p => b
  if (.not. associated (a, p)) STOP 1
contains
subroutine bar(p)
  integer, pointer, dimension(:) :: p
end subroutine
function foo() result(r)
  integer, pointer, dimension(:) :: r

  r => b
end function
end program

