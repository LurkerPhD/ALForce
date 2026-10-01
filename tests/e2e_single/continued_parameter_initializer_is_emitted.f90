!     A PARAMETER whose initializer is CONTINUED must be declared, exactly
!     like a single-line one.
!
!     LAPACK writes its numeric limits this way (la_constants.f90, slamch),
!     and the whole family -- smlnum, bignum, safmin, safmax, tsml, tbig --
!     is ONE declaration shape.  When the declaration was dropped, every
!     reference to it became an undeclared name: 91 error lines in the
!     all-C++ build, all of them this same shape.
!
!     The continuation was never the cause.  The initializer's arithmetic
!     could not be FOLDED once an operand rendered as a call
!     (REAL(RADIX(0._WP),WP), MINEXPONENT(0._WP)), so the whole initializer
!     rendered empty and the PARAMETER was dropped.  The single-line sibling
!     WP survived only because its KIND(1.E0) needs no arithmetic at all --
!     so the fixture keeps BOTH, which is what makes the continuation the
!     variable under test rather than something else in the file.
!
!     Free form, and the file is .f90, because that is how the corpus writes
!     it: la_constants.f90 is free-form Fortran where the continuation is a
!     trailing '&'.  In fixed form the same source would use column 6
!     instead and would be a different fixture.
!
!     An e2e case rather than a text assertion: the defect is a name that
!     does not resolve, i.e. a build failure, and the fix is that the value
!     is right.  The program prints the folded constant, so a declaration
!     that reappears with the WRONG value is a DIFF rather than a pass.  The
!     expected output is gfortran's own, not written down here.
!
!     The value is also pinned against gfortran at both integer widths in
!     tests/unit/test_param_model_inquiry_fold.py, which is a different
!     question (the folding rule) from this one (the declaration survives).
program gapcgparam
  implicit none
  real :: r
  call paramr(r)
  print '(A,1PE12.5)', 'SAFMIN', r
end program gapcgparam

subroutine paramr(r)
  implicit none
  integer, parameter :: wp = kind(1.e0)
  real(wp), parameter :: safmin = real(radix(0._wp),wp)**max( &
     minexponent(0._wp)-1, &
     1-maxexponent(0._wp) &
  )
  real :: r
  r = safmin
end subroutine paramr
