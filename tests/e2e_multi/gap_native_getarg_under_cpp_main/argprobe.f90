!     gap_native_getarg_under_cpp_main — native (unconverted) Fortran worker.
!     Source: benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/env/system.f90
!             (get_argument), called from the converted multicharge test driver.
!
!     Reads the program name (argument 0) through GET_COMMAND_ARGUMENT.
!     Under a Fortran main the gfortran runtime has received argc/argv and
!     reports STATUS=0, LENGTH>0; under alforce's weak C++ main the runtime's
!     argument state was never set, so STATUS=42 and LENGTH=0.
      SUBROUTINE GAP_PROBE_ARGS(OK)
      IMPLICIT NONE
      INTEGER, INTENT(OUT) :: OK
      CHARACTER(LEN=256) :: ARG
      INTEGER :: ALEN, ASTAT

      ARG = ' '
      ALEN = 0
      ASTAT = 0
      CALL GET_COMMAND_ARGUMENT(0, ARG, ALEN, ASTAT)

      IF (ASTAT == 0 .AND. ALEN > 0) THEN
         OK = 1
      ELSE
         OK = 0
      END IF
      END SUBROUTINE GAP_PROBE_ARGS
