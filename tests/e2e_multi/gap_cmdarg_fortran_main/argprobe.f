C gap_cmdarg_fortran_main — GET_COMMAND_ARGUMENT fails under a Fortran main
C Source: benchmarks/MYSTRAN/Source/MAIN/READ_CL.f90 (stem READ_CL)
C
C Root cause: converted GET_COMMAND_ARGUMENT/getarg/iargc rely on the C++
C runtime globals _f2c_argc/_f2c_argv, which are only populated by the
C C++ weak `main` (f2c::init_command_args). When the executable's main
C program is still Fortran (mixed build), those globals stay 0/nullptr,
C so GET_COMMAND_ARGUMENT returns an empty argument / length 0.
C In MYSTRAN this made READ_CL return NC_FILNAM=0, so
C READ_INPUT_FILE_NAME fell into the interactive filename prompt and
C hung (benchmark TIMEOUT).
C
C Fortran:    PASS (GET_COMMAND_ARGUMENT(0) returns non-empty program name)
C alforce:    FAIL (DIFF: C++ sees an empty command line)
      SUBROUTINE ARGPROBE ( FILNAM, NC )

      IMPLICIT NONE

      CHARACTER(LEN=*), INTENT(OUT)   :: FILNAM            ! Program name on command line
      INTEGER, INTENT(OUT)            :: NC                ! Length of FILNAM (0 if no argument visible)
      INTEGER                         :: STATUS            ! Status from GET_COMMAND_ARGUMENT

      INTRINSIC                       :: GET_COMMAND_ARGUMENT

      NC = 0
      FILNAM = ' '
      CALL GET_COMMAND_ARGUMENT ( 0, FILNAM, NC, STATUS )

      RETURN

      END SUBROUTINE ARGPROBE
