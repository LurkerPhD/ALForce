! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / null_actual_2.f90
! Red: CPP_BUILD_FAIL -- cluster intrinsic-as-external
! Root cause (triage): a builtin is used as a procedure name that is
! undeclared or has the wrong arity: too few arguments to function ‘f2c_i4
! null_(void*)’
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/104126
!
! Contributed by G. Steinmetz 
!
program p
   use iso_c_binding, only: c_char
   character(len=:,kind=c_char), pointer :: d
   call s(null(d))
   call s(null())
contains
   subroutine s(x) bind(c)
      character(len=:, kind=c_char), pointer, intent(in) :: x
   end
end
