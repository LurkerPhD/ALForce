! gap_derived_type_alloc_component_layout_variant — nested derived-type
! member: the module variable's struct OUTER_TYPE contains a member of
! INNER_TYPE, whose own ALLOCATABLE component (X) sits between scalar
! fields.  The ABI-layout rule must propagate through the nested member:
! OUTER_TYPE is typed by the module variable ARR(:), and INNER_TYPE is only
! referenced as OUTER_TYPE's member — no module variable is typed by
! INNER_TYPE directly.
!
! Discriminating variant: a fix that maps only structs DIRECTLY typed by a
! module variable to the ABI layout (fortran_array components) but leaves
! nested member structs on the session layout passes the base gap test and
! still fails here — INNER_TYPE keeps f2c::arr for its ALLOCATABLE X, so
! INNER_TYPE%B lands at the wrong byte offset of the native record and the
! native main reads back the default 0.
!
!   MODULE:    INNER_TYPE (A, ALLOCATABLE X(:), B)   — B follows X
!              OUTER_TYPE (P, I(INNER_TYPE), Q)       — Q follows I
!              ARR(:) of OUTER_TYPE (module variable)
!   converted: SETTER writes ARR(2)%I%B and ARR(2)%Q
!   native:    MAIN allocates ARR(2) and reads both fields back
!
! Fortran:   PASS (NESTED_B=7, OUTER_Q=9)
! alforce:   FAIL without nested propagation (NESTED_B=0, OUTER_Q=0)

      MODULE GAP_DT_LAYOUT_VARIANT_MOD

      IMPLICIT NONE

      SAVE

      TYPE INNER_TYPE
         INTEGER                  :: A = 0
         REAL(8), ALLOCATABLE     :: X(:)
         INTEGER                  :: B = 0
      END TYPE INNER_TYPE

      TYPE OUTER_TYPE
         INTEGER                  :: P = 0
         TYPE(INNER_TYPE)         :: I
         INTEGER                  :: Q = 0
      END TYPE OUTER_TYPE

      TYPE(OUTER_TYPE), ALLOCATABLE :: ARR(:)

      END MODULE GAP_DT_LAYOUT_VARIANT_MOD
