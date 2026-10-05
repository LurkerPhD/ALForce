! gap_derived_type_alloc_component_layout — the converted target (mirrors
! LOADC.f03's write of EIG_PARAMS(I)%STATSUB_REF).
!
! The converted unit writes two fields of the native-allocated EIG_PARAMS:
!   * SID         — a scalar field BEFORE the ALLOCATABLE components:
!                   its C++ offset (52) matches gfortran's (52), so the
!                   write lands correctly in both builds.
!   * STATSUB_REF — the trailing scalar field AFTER the ALLOCATABLE
!                   components: its C++ offset (288) differs from
!                   gfortran's (432), so the converted unit writes to the
!                   middle of the native MODE_NUM descriptor and the
!                   native reader still sees the default 0.
!
! This file is the one alforce converts to C++ in the mixed build; the
! module and the main program stay native Fortran (same split as MYSTRAN:
! ALLOCATE_MODEL_STUF.f90 / LINK4.f90 native, LOADC.f03 converted).

      SUBROUTINE GAP_DT_LAYOUT_SETTER

      USE GAP_DT_LAYOUT_MOD

      IMPLICIT NONE

      EIG_PARAMS(2)%SID         = 7
      EIG_PARAMS(2)%STATSUB_REF = 5

      RETURN

      END SUBROUTINE GAP_DT_LAYOUT_SETTER
