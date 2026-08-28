! gap_derived_type_alloc_component_layout_variant — main program (native
! side, mirrors ALLOCATE_MODEL_STUF.f90 / LINK4.f90): allocates ARR(2) with
! native Fortran (72-byte descriptor components), zeroes the fields, calls
! the converted SETTER, then reads back the two nested fields.
!
! Fortran build:  NESTED_B=7, OUTER_Q=9
! mixed build:    NESTED_B=0, OUTER_Q=0 without nested ABI-layout
!                 propagation (writes land inside the native X descriptor /
!                 after a too-short INNER_TYPE record).

      PROGRAM GAP_DT_LAYOUT_VARIANT_MAIN

      USE GAP_DT_LAYOUT_VARIANT_MOD

      IMPLICIT NONE

      ALLOCATE (ARR(2))

      ARR(1)%P = 0
      ARR(1)%I%A = 0
      ARR(1)%I%B = 0
      ARR(1)%Q = 0
      ARR(2)%P = 0
      ARR(2)%I%A = 0
      ARR(2)%I%B = 0
      ARR(2)%Q = 0

      CALL GAP_DT_LAYOUT_VARIANT_SETTER

      WRITE(*,'(A,I0)') 'NESTED_B=', ARR(2)%I%B
      WRITE(*,'(A,I0)') 'OUTER_Q=', ARR(2)%Q

      END PROGRAM GAP_DT_LAYOUT_VARIANT_MAIN
