      PROGRAM DRIVER
C gap_proc_name_if_only - cross-file driver (stays Fortran in the
C mixed build).  Calls USECASE with a non-matching and a matching
C name so both IF branches produce reference output.
      INTEGER NAME
      INTEGER CASEVAL
      CASEVAL = 4HCASE
      NAME = 1
      CALL USECASE( NAME )
      NAME = CASEVAL
      CALL USECASE( NAME )
      END
