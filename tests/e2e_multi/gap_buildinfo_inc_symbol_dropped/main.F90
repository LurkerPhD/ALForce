! gap_buildinfo_inc_symbol_dropped — a .F90 source whose trailing angle-bracket
! #include <BUILD_INFO.F90.inc> pulls in THREE SUBROUTINE definitions that the
! file's own code CALLs (MYSTRAN PRINT_BUILD_INFO pattern: the .inc is generated
! by CMake at configure time and expanded by the Fortran compiler via
! include_directories; when deepf2c runs the .inc does not exist yet, and here
! it additionally lives in a separate geninc/ dir off the pipeline --include-dir
! list, so step2_preproc cannot resolve it and DROPS the directive).
!
! The call targets PRINT_BUILD_CONSTANTS / PRINT_STATIC_LIB_LIST /
! PRINT_ALL_LICENSES are defined ONLY inside the dropped .inc, so they are
! neither emitted into the generated .cpp nor compiled from any other
! translation unit.  The mixed build links main.cpp (which references
! print_build_constants_ / print_static_lib_list_ / print_all_licenses_)
! together with the driver, and the linker fails with
!   undefined reference to `print_build_constants_' etc.
! exactly as in the MYSTRAN PRINT_BUILD_INFO BUILD_FAIL (bisect_logs/010.log).
!
! This differs from gap_preproc_include_buildtime_inc (whose C++ target
! mixed-links the .inc's Fortran copy so the included subroutines exist and the
! failure is a g++ syntax error on a passthrough #include): here the included
! subroutines are called by the file's OWN code, so dropping the directive
! silently deletes the definitions of symbols that remain referenced.
!
! Source: benchmarks/MYSTRAN/Source/MAIN/PRINT_BUILD_INFO.F90
! Prod cycle: MAIN/PRINT_BUILD_INFO  Failure: BUILD_FAIL
!   /usr/bin/ld: PRINT_BUILD_INFO.cpp: undefined reference to
!     `print_build_constants_' / `print_static_lib_list_' /
!     `print_all_licenses_'
SUBROUTINE PRINT_BUILD_INFO (PRINT_LICENSES)
   IMPLICIT NONE
   LOGICAL, INTENT(IN) :: PRINT_LICENSES

   IF (.NOT. PRINT_LICENSES) THEN
      CALL PRINT_BUILD_CONSTANTS(6)
      CALL PRINT_STATIC_LIB_LIST(6)
   ELSE
      CALL PRINT_ALL_LICENSES(6)
   END IF

END SUBROUTINE PRINT_BUILD_INFO

#include <BUILD_INFO.F90.inc>
