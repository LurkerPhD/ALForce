! Fortran driver: provides the PROGRAM entry point so the SUBROUTINE-only
! main.F90 links into a runnable executable.  Not converted by deepf2c.
! PRINT_OTHER (defined in the Fortran reference build via the expanded
! OTHERGEN.inc) is intentionally NOT called here: the C++ target links
! driver.f90 + main.cpp only (no Fortran-syntax .inc compiled — the
! pipeline drops the unresolvable directive, so main.cpp never references
! PRINT_OTHER), which keeps the CMake wiring identical across gfortran and
! ifort without the gfortran-only "-x f95" language-force hack.
PROGRAM MAIN
   CALL FIRST_PART
   CALL SECOND_PART
END PROGRAM MAIN
