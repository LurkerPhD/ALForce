C gap_get_command_argument — GET_COMMAND_ARGUMENT intrinsic lowered as a user
C subroutine call → undefined link-time symbol
C Source: benchmarks/MYSTRAN/Source/MAIN/READ_CL.f90
C Prod cycle: MAIN/READ_CL  Failure: BUILD_FAIL
C   READ_CL.cpp:(.text+0x72): undefined reference to `get_command_argument_'
C
C Root cause: GET_COMMAND_ARGUMENT is a standard Fortran 2003 intrinsic but
C is missing from src/intrinsics.py FORTRAN_INTRINSIC_TO_C (and therefore
C INTRINSIC_NAMES).  The `INTRINSIC :: GET_COMMAND_ARGUMENT` declaration and
C the CALL are treated as a user subroutine: the generated .h forward-
C declares `f2c_real F2C_ABI_PROC(get_command_argument)(void*,...)` and the
C .cpp calls it, so the link fails — no symbol get_command_argument_ exists
C (it is a compiler intrinsic, not a library function).
C
C e2e semantics (binary run with no command-line args): argument #1 does not
C exist, so LENGTH=0 and STATUS is set positive; the program's
C `IF (STATUS /= -1) STATUS = NC_FILNAM` then yields STATUS=0.  After a fix
C the generated C++ must resolve the call to the f2c runtime hook (the same
C semantics, verified by the diff against this Fortran reference) and print
C PASS 0 0.
      PROGRAM GAP_GET_COMMAND_ARGUMENT
      IMPLICIT NONE
      INTEGER :: NC_FILNAM, STATUS
      CHARACTER(LEN=256) :: FILNAM
      INTRINSIC :: GET_COMMAND_ARGUMENT
      NC_FILNAM = 0
      FILNAM(1:256) = ' '
      CALL GET_COMMAND_ARGUMENT ( 1, FILNAM, NC_FILNAM, STATUS )
      IF ( STATUS /= -1 ) THEN
        STATUS = NC_FILNAM
      END IF
      IF ( STATUS == 0 .AND. NC_FILNAM == 0 ) THEN
        PRINT *, 'PASS', NC_FILNAM, STATUS
      ELSE
        PRINT *, 'FAIL', NC_FILNAM, STATUS
      END IF
      END
