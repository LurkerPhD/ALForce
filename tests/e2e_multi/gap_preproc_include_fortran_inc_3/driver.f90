! Fortran driver: provides the PROGRAM entry point so the SUBROUTINE-only
! main.F90 links into a runnable executable (mirrors MYSTRAN linking
! PRINT_BUILD_INFO into the binary).  Not converted by alforce.
PROGRAM MAIN
   CALL PRINT_BUILD_INFO(.FALSE.)
END PROGRAM MAIN
