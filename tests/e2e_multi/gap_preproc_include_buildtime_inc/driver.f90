! Fortran driver: provides the PROGRAM entry point so the SUBROUTINE-only
! main.F90 links into a runnable executable (mirrors MYSTRAN linking
! PRINT_BUILD_INFO into the binary).  Not converted by deepf2c.
PROGRAM MAIN
   CALL PRINT_BUILD_INFO(.FALSE.)
   CALL PRINT_BUILD_INFO(.TRUE.)
END PROGRAM MAIN
