! gap_param_save_static_same_file — file-local PARAMETER constant collides
! with a -fno-automatic (SAVE) local variable of the same name in the SAME
! file, both hoisted to file-scope `static` → redefinition (BUILD_FAIL).
!
! Source: benchmarks/MYSTRAN/Source/UTIL/OUTPUT2_UTILS.f90
!   SUBROUTINE WRITE_OP2_GEOM_EPT
!     CHARACTER(8*BYTE), PARAMETER :: TABLE_NAME = "EPT"
!   SUBROUTINE WRITE_OP2_GEOM
!     CHARACTER(LEN=8*BYTE) :: TABLE_NAME        ! plain local, no SAVE
! Prod cycle: OUTPUT2_UTILS  Failure: BUILD_FAIL
!   OUTPUT2_UTILS.cpp:22: error: redefinition of 'f2c::fstring<8> table_name'
!   OUTPUT2_UTILS.cpp:15: note: 'f2c::fstring<8> table_name' previously
!   declared here (static f2c::fstring<8> table_name = "EPT";)
!
! Mechanism: ParamCollectPass emits the PARAMETER as a file-scope
! `static f2c::fstring<8> table_name = "EPT";`.  Under --fno-automatic the
! SAVE path ALSO hoists the same-named plain local of another subroutine
! to a second file-scope `static f2c::fstring<8> table_name = {};`.
! Two file-scope definitions of one name in one translation unit → C++
! redefinition error.  (The cross-file variant extern+static is covered by
! e2e_multi/gap_param_save_static_conflict; this is the same-file variant.)
!
! NEEDS_FNO_AUTOMATIC
! Fortran: PASS (prints "EPT" then "GEOM1")
! deepf2c: FAIL (C++ compile error: redefinition of 'table_name')
      PROGRAM GAP_MAIN
      CALL GAP_SUB1()
      CALL GAP_SUB2()
      END PROGRAM GAP_MAIN

      SUBROUTINE GAP_SUB1
      CHARACTER(8), PARAMETER :: TABLE_NAME = "EPT"
      WRITE(*,*) TABLE_NAME
      END SUBROUTINE GAP_SUB1

      SUBROUTINE GAP_SUB2
      CHARACTER(8) :: TABLE_NAME
      TABLE_NAME = "GEOM1"
      WRITE(*,*) TABLE_NAME
      END SUBROUTINE GAP_SUB2
