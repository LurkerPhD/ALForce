! A COMPLEX(8) (COMPLEX*16) DATA initializer whose components are written
! with the DOUBLE-PRECISION literal suffix.
!
! F2018 7.4.4.2 / R716: a real literal's KIND comes from its suffix — `D0`
! is a DOUBLE PRECISION constant, `E0` without one is default REAL.  `0.7D0`
! must therefore carry the full 8-byte value, and every component of a
! COMPLEX(8) initializer is double.
!
! The converter emitted the COMPLEX(8) constructor with a SINGLE-precision
! literal — `f2c_c16(0.7E0f, -0.8E0f)` — so each component was rounded to
! float and then widened: `0.7` became `0.69999998807907104` instead of
! `0.69999999999999996`.
!
! Measured on LAPACK's BLAS driver zblat1, whose CX1/CY1/CT8 DATA decks are
! written with `D0`: every COMPLEX16 Level-1 check then differed from its
! expected value by ~1e-8 — far over the double-precision threshold — and
! `ZDOTC` failed 23 of 32 cases, 229 numerical errors in the suite summary.
! The REAL/DOUBLE/COMPLEX sections were clean, which is what identifies the
! defect as the COMPLEX constructor's literal, not the arithmetic.
!
! The assertion is the printed value at double precision: a constructor that
! kept `f` (or that dropped the constructor and assigned through a temporary
! of the wrong width) cannot reproduce it.
program data_c16_d_literal
  implicit none
  complex(8) :: z(2)
  data z(1) /(0.7D0,-0.8D0)/, z(2) /(-0.1D0,-0.9D0)/
  print '(2ES24.16)', z(1), z(2)
end program
! CHECK: NOT 0.7E0f
! CHECK: NOT 0.1E0f
