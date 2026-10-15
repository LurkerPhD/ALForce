! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr77260_2.f90
! Red: CPP_BUILD_FAIL -- cluster intrinsic-as-external
! Root cause (triage): a builtin is used as a procedure name that is
! undeclared or has the wrong arity: ‘f2_’ was not declared in this scope;
! did you mean ‘f2c’?
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "-Wall" }
module foo

   implicit none

   private
   public f1,f2

   contains

      integer function f1()
         integer f2
         integer f3           ! { dg-warning "Unused variable" }
         f1=5
      entry f2
         f2=8
      end function
end module

program test
   use foo
   implicit none
   print *,f2()
end program
