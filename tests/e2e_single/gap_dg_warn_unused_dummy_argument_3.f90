! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / warn_unused_dummy_argument_3.f90
! Red: CPP_BUILD_FAIL -- cluster intrinsic-as-external
! Root cause (triage): a builtin is used as a procedure name that is
! undeclared or has the wrong arity: too few arguments to function
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "-Wunused-dummy-argument -Wunused-parameter" }
! PR 48847 - we used to generate a warning for g(), and none for h()
program main
contains
  function f(g,h)
    interface
       real function g()
       end function g
    end interface
    interface
       real function h()  !  { dg-warning "Unused dummy argument" }
       end function h
    end interface
    real :: f
    f = g()
  end function f
end program main
