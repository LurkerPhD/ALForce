C gap_cmdarg_fortran_main — Fortran main that calls a converted subroutine
C Source: benchmarks/MYSTRAN/Source/MAIN/READ_CL.f90 (stem READ_CL)
C
C Mixed build reproduction: the main PROGRAM stays Fortran (like
C MYSTRAN.f90), only ARGPROBE is converted to C++. Under this link the
C C++ runtime never receives the command line, so GET_COMMAND_ARGUMENT
C inside ARGPROBE sees an empty argument. The self-check prints PASS
C when argv[0] is visible (Fortran) and FAIL when it is not (C++).
C
C Fortran:    PASS
C deepf2c:    FAIL (DIFF)
      PROGRAM GAP_CMDARG

      CHARACTER*256                   :: FILNAM
      INTEGER                         :: NC

      CALL ARGPROBE ( FILNAM, NC )

      IF ( NC .GT. 0 ) THEN
         PRINT *, 'ARGPROBE: PASS'
      ELSE
         PRINT *, 'ARGPROBE: FAIL'
      END IF

      END PROGRAM GAP_CMDARG
