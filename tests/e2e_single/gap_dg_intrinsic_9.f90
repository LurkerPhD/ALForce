! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / intrinsic_9.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): no matching function for call to ‘max_double(const
! char [2], const char [2])’
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR fortran/92754
!
! Contributed by G. Steinmetz
!

program p
   integer :: max
   block
      character :: x = max('a','b')
      !print *, x
      if (x /= 'b') stop 1
   end block
end
