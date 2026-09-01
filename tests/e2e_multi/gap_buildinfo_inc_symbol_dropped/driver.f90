! Fortran driver: PROGRAM entry point calling the SUBROUTINE-only main.F90
! (mirrors MYSTRAN linking PRINT_BUILD_INFO into the binary).
! Not converted by deepf2c.
PROGRAM MAIN
   CALL PRINT_BUILD_INFO(.FALSE.)
   CALL PRINT_BUILD_INFO(.TRUE.)
   WRITE(*,'(A)') 'PASS'
END PROGRAM MAIN
