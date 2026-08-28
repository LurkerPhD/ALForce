! gap_derived_type_alloc_component_layout — main program (mirrors the
! native side: ALLOCATE_MODEL_STUF.f90 allocates EIG_PARAMS, LINK4.f90
! reads EIG_PARAMS(ISUB)%STATSUB_REF).
!
! Allocates the derived-type array with native Fortran (72-byte
! ALLOCATABLE-component descriptors), zeroes the fields, calls the
! converted SETTER, then self-checks the two fields:
!
! Fortran build:  SID=7, STATSUB_REF=5   (both writes land correctly)
! mixed build:    SID=7, STATSUB_REF=0   (STATSUB_REF written at C++
!                 offset 288 lands inside the native MODE_NUM descriptor;
!                 the native read at offset 432 still sees the default 0)
!
! The DIFF on the STATSUB_REF line is the exact regression of the SOL 105
! buckling run in 105_two_statsubs.bdf (subcase 3's STATSUB(PRELOAD)=1
! resolved correctly inside LOADC, but LINK4 read STATSUB_REF=0 and never
! switched UG_COL to the requested preload displacement field).

      PROGRAM GAP_DT_LAYOUT_MAIN

      USE GAP_DT_LAYOUT_MOD

      IMPLICIT NONE

      ALLOCATE (EIG_PARAMS(2))

      EIG_PARAMS(1)%SID         = 1
      EIG_PARAMS(1)%STATSUB_REF = 0
      EIG_PARAMS(2)%SID         = 0
      EIG_PARAMS(2)%STATSUB_REF = 0

      CALL GAP_DT_LAYOUT_SETTER

      WRITE(*,'(A,I0)') 'SID=', EIG_PARAMS(2)%SID
      WRITE(*,'(A,I0)') 'STATSUB_REF=', EIG_PARAMS(2)%STATSUB_REF

      END PROGRAM GAP_DT_LAYOUT_MAIN
