! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / data_stmt_pointer.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘x’ was not declared in this scope
! ------------------------------------------------------------------------

! { dg-do run }
program foo
   real, pointer :: p
   real, save, target :: x = 42
   data p / x /
   if (p /= 42) stop 1
   call bar
end program foo

subroutine bar
   type bah
     integer, pointer :: p
   end type bah
   type(bah) a
   integer, save, target :: i = 42
   data a%p / i /
   if (a%p /= 42) stop 2
end subroutine

