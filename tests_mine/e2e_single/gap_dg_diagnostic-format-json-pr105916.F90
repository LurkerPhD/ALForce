! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / diagnostic-format-json-pr105916.F90
! Red: CPP_BUILD_FAIL -- cluster duplicate-emission
! Root cause (triage): a unit is emitted more than once: redefinition of
! ‘void MAIN__()’
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "-fdiagnostics-format=json-stderr -fmax-errors=1 -Wfatal-errors" }

program main
    implicit none
    print*, "Hello World!"
end program main

! We expect an empty array as the JSON output.
#if 0
{ dg-begin-multiline-output "" }
[]
{ dg-end-multiline-output "" }
#endif  
