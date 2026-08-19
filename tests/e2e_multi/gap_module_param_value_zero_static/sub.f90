! C NEEDS_FNO_AUTOMATIC
! gap_module_param_value_zero_static — a USE ... ONLY imported module PARAMETER
! (HALF, CONV_RAD_DEG) used as a scalar VALUE in arithmetic.  Under
! -fno-automatic deepf2c hoists the USE-imported names to zero-initialized
! file-local statics instead of inlining the PARAMETER literals → silently
! wrong numeric results (DIFF).
!
! Source: benchmarks/MYSTRAN/Source/LK9/L91/PRINCIPAL_STRAIN_2D.f90
!   USE CONSTANTS_1, ONLY : HALF, CONV_RAD_DEG
!   ANGLE  = (HALF*DATAN2(SXY,SX - SY))*CONV_RAD_DEG
!   MEAN   = HALF*(SX + SY)
!   SMAJOR = MEAN + SXYMAX / 2
!   SMINOR = MEAN - SXYMAX / 2
! Prod cycle: PRINCIPAL_STRAIN_2D  Failure: DIFF
!   PRINCIPAL_STRAIN_2D.cpp:
!     static f2c_r8 half = {};
!     static f2c_r8 conv_rad_deg = {};
!   → HALF=0, CONV_RAD_DEG=0 → ANGLE=0, MEAN=0, SMAJOR=SMINOR=±SXYMAX/2
!   (Benchmark/SB-VD0114.DAT: 21 diffs — SMAJOR 7.62306E-05 vs 4.99090E-05)
!
! Root cause: with --fno-automatic the constant-value USE import is treated as
! SAVE storage but the PARAMETER value is never materialized, so the generated
! file-scope static stays zero.  Fortran compilers inline PARAMETERs regardless
! of -fno-automatic, so the Fortran reference is correct.
!
! Test simplifications (same zero-static failure mode):
!   - ANGLE is computed as HALF*(SX+SY)*CONV_RAD_DEG (both imported constants
!     appear in arithmetic) instead of the DATAN2 form, and SQRT is used
!     generically instead of the specific DSQRT — keeping the repro free of
!     intrinsic-specific lowering while exercising the identical code path.
!   - The driver scales the SB-VD0114.DAT ply-1 strains by 1E5 so the diff
!     harness's fuzzy numeric comparison (absolute tolerance 0.5) flags the
!     wrong MEAN/SMAJOR/SMINOR/ANGLE.
!
! NEEDS_FNO_AUTOMATIC is required to reproduce the production DIFF: without it
! deepf2c emits either an F2C_ABI_MODULE(...) reference (module not in the
! pipeline input) or a bare undeclared identifier (module in the input) — both
! BUILD_FAIL, not the silent zero-static DIFF seen in production.
!
! Fortran: PASS (prints ANGLE≈150.8, MEAN=2.6321650, SMAJOR=7.6230600,
!                 SMINOR=-2.3587300)
! deepf2c: FAIL (DIFF — MEAN/SMAJOR/SMINOR/ANGLE computed with HALF=0)
      SUBROUTINE PRINCIPAL ( SX, SY, SXY, ANGLE, SMAJOR, SMINOR, SXYMAX, MEAN )
      USE GAP_PS2D_CONST, ONLY : HALF, CONV_RAD_DEG
      IMPLICIT NONE
      REAL(8), INTENT(IN)  :: SX, SY, SXY
      REAL(8), INTENT(OUT) :: ANGLE, SMAJOR, SMINOR, SXYMAX, MEAN
      ANGLE  = HALF*(SX + SY)*CONV_RAD_DEG
      SXYMAX = SQRT((SX - SY)**2 + SXY**2)
      MEAN   = HALF*(SX + SY)
      SMAJOR = MEAN + SXYMAX / 2
      SMINOR = MEAN - SXYMAX / 2
      END SUBROUTINE PRINCIPAL
