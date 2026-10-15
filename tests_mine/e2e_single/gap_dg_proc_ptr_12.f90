! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / proc_ptr_12.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): cannot convert ‘f2c_i4*’ {aka ‘int*’} to ‘f2c_r4’
! {aka ‘float’} in assignment
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR 36704: Procedure pointer as function result
!
! Contributed by Janus Weil <janus@gcc.gnu.org>

procedure(integer),pointer :: p
p => foo()
if (p(-1)/=1) STOP 1
contains
  function foo() result(bar)
    procedure(integer),pointer :: bar
    bar => iabs
  end function
end
