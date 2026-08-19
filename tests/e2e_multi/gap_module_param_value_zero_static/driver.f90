! gap_module_param_value_zero_static — native Fortran entry point that calls the
! converted subroutine with the SB-VD0114.DAT ply-1 strain values scaled by 1E5
! (so the diff harness's fuzzy numeric comparison flags the wrong
! MEAN/SMAJOR/SMINOR/ANGLE) and prints the computed principal-strain outputs.
! f2c_diff.py compares the Fortran vs C++ stdout (printed reference values are
! the self-check).
      PROGRAM DRIVER
      IMPLICIT NONE
      REAL(8) :: SX, SY, SXY, ANGLE, SMAJOR, SMINOR, SXYMAX, MEAN
      SX = 7.62306D0
      SY = -2.35873D0
      SXY = -7.33985D-07
      CALL PRINCIPAL( SX, SY, SXY, ANGLE, SMAJOR, SMINOR, SXYMAX, MEAN )
      PRINT 10, 'ANGLE  =', ANGLE
      PRINT 10, 'SXYMAX =', SXYMAX
      PRINT 10, 'MEAN   =', MEAN
      PRINT 10, 'SMAJOR =', SMAJOR
      PRINT 10, 'SMINOR =', SMINOR
 10   FORMAT(A10,1X,ES14.7)
      END PROGRAM DRIVER
