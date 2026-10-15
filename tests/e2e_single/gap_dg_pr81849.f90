! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr81849.f90
! Red: CPP_BUILD_FAIL -- cluster kind-or-array-scalar-mapping
! Root cause (triage): kind / array-vs-scalar mapping: no matching function
! for call to ‘any(bool)’
! ------------------------------------------------------------------------

! { dg-do run }
! PR fortran/81849
program p
   implicit none
   integer  :: n=3
   if (any(g() /= f())) stop 1
   contains
      function g()
         real g(n)
         g = 7
      end function g
      function f() result(r)
         real r(n)
         r = 7
      end function f
end program
