!     gap_native_getarg_under_cpp_main — converted PROGRAM provides the C++
!     weak main; a native Fortran subroutine in the same link calls
!     GET_COMMAND_ARGUMENT and must still see the command line.
!     Source: benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/test/unit/main.f90
!     (+ mctc-lib src/mctc/env/system.f90 get_argument)
!     Prod cycle: build/_deps/multicharge-src/test/unit/main.f90
!                 failure: CRASHED (all test binaries lost their suite-name
!                 argument, ran all suites, ctest timed out / exited 8)
!
!     Root cause: the converter emits a weak C++ main that calls
!     f2c::init_command_args(argc, argv), which only stages alforce's own
!     _f2c_argc/_f2c_argv.  It never initialises libgfortran's command-line
!     state (_gfortran_set_args), so native Fortran code in the same
!     executable calling GET_COMMAND_ARGUMENT/GETARG/IARGC gets STATUS=42
!     and LENGTH=0 (gfortran: no arguments were set).
!
!     Fortran:   PASS (STATUS=0, LENGTH>0 for argv[0])
!     alforce:   FAIL (DIFF: native get_command_argument sees STATUS=42)
      PROGRAM GAP_NATIVE_GETARG_MAIN
      IMPLICIT NONE
      INTEGER :: OK

      CALL GAP_PROBE_ARGS(OK)

      IF (OK == 1) THEN
         PRINT *, 'PASS'
      ELSE
         PRINT *, 'FAIL'
      END IF
      END PROGRAM GAP_NATIVE_GETARG_MAIN
