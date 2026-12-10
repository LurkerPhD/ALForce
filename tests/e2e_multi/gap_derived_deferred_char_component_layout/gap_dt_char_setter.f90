! gap_derived_deferred_char_component_layout — the converted target.
!
! Writes the integer field that FOLLOWS the deferred-length allocatable
! character component of a native-allocated derived-type array:
!
!   SUITES(1)%ID = 42
!
! In the mixed build this is compiled from C++.  alforce's C++ struct puts
! ID at offset 16 (after f2c::fortran_char's {len@0,data@8}), while gfortran
! stores ID at offset 8 (after only the data pointer; the character length
! lives at offset 16).  So the converted write lands in gfortran's hidden
! length slot and the native reader keeps seeing the pre-set value.
!
! Only this file is linked as C++; the module and the main program stay
! native Fortran — exactly the fftpack split (testdrive.F90 native, only the
! driver main.f90 converted).

      SUBROUTINE SET_SUITE_ID

      USE GAP_DT_CHAR_MOD, ONLY: SUITES

      IMPLICIT NONE

      SUITES(1)%ID = 42

      RETURN

      END SUBROUTINE SET_SUITE_ID
