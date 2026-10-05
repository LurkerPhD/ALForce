! gap_module_param_value_zero_static — module defining the PARAMETER constants
! that the converted subroutine imports via USE ... ONLY.  Converted to C++
! together with sub.f90 (the module must be in the pipeline input for alforce
! to emit the local zero static — see f2c_convert.txt / README.md).
      MODULE GAP_PS2D_CONST
      IMPLICIT NONE
      REAL(8), PARAMETER :: TWO          = 2.0D0
      REAL(8), PARAMETER :: HALF         = 1.0D0/TWO
      REAL(8), PARAMETER :: ONE80        = 180.0D0
      REAL(8), PARAMETER :: PI           = 3.1415926535897932384626433832795D0
      REAL(8), PARAMETER :: CONV_RAD_DEG = ONE80/PI
      END MODULE GAP_PS2D_CONST
