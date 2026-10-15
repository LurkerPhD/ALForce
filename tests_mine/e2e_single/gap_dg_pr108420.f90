! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr108420.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): no matching function for call to ‘transfer(const
! char [2], const char [2], int)’
! ------------------------------------------------------------------------

! { dg-do compile }
! PR fortran/108420
! Contributed by G.Steinmetz

program p
  character :: c = 'c'
  logical   :: m = .true.
  print *, merge(transfer('a', 'b', 0), c, .true.)
  print *, merge(transfer('a', 'b', 0), c, m)
end
