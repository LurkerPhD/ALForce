! CODEGEN_CHECK
! A PARAMETER whose initializer is CONTINUED must be declared, exactly like
! a single-line one.
!
! LAPACK writes its numeric limits this way (`la_constants.f90`, `slamch`),
! and the whole family -- smlnum, bignum, safmin, safmax, tsml, tbig -- is
! ONE declaration shape.  When the declaration was dropped, every reference
! to it became an undeclared name: 91 error lines in the all-C++ build, all
! of them this one shape.
!
! The continuation was never the cause: the initializer's arithmetic could
! not be FOLDED once an operand rendered as a call (`REAL(RADIX(0._WP),WP)`,
! `MINEXPONENT(0._WP)`), so the whole initializer rendered empty and the
! PARAMETER was dropped.  The single-line sibling `WP` survived only because
! its `KIND(1.E0)` needs no arithmetic -- so the fixture keeps BOTH, which
! makes the continuation the variable under test rather than something else
! in the file.
!
! The widths are deliberately NOT part of the pattern: this check runs in
! all four configs and `-fdefault-real-8` widens both the `KIND(1.E0)`
! selector and the folded constant, so pinning `f2c_r4`/`f2c_i4` would make
! the assertion false in the i8 configs.  The value itself is pinned against
! gfortran at both widths by the e2e twin
! tests/e2e_single/continued_parameter_initializer_is_emitted.f90; what this
! check adds is that the DECLARATION is emitted at all, which is the
! structural half of the same defect.
!
! CHECK: HAS safmin =
! CHECK: HAS wp =
      SUBROUTINE P(R)
      INTEGER, PARAMETER :: WP = KIND(1.E0)
      REAL(WP), PARAMETER :: SAFMIN = REAL(RADIX(0._WP),WP)**MAX( &
         MINEXPONENT(0._WP)-1, &
         1-MAXEXPONENT(0._WP) &
      )
      REAL R
      R = SAFMIN
      RETURN
      END
