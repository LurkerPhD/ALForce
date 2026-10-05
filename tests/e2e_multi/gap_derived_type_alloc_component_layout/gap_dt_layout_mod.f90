! gap_derived_type_alloc_component_layout — module defining a derived type
! whose ALLOCATABLE components sit between the scalar fields and a trailing
! integer field (STATSUB_REF).
!
! Mirror of MYSTRAN Modules/MODEL_STUF.f03 TYPE EIG_PARAMS_TYPE.  In the
! mixed build the derived-type array EIG_PARAMS(:) is allocated by native
! Fortran (UTIL/ALLOCATE_MODEL_STUF.f90 stays .f), so each element is a
! gfortran descriptor record: the four ALLOCATABLE components
! (EIGEN_VAL/MODE_NUM/GEN_MASS/EIGEN_VEC) occupy 72 bytes each, and
! STATSUB_REF lands at offset 432 in a 440-byte element.
!
! alforce's generated C++ struct for the same type uses f2c::arr (32/40
! bytes per component), so its STATSUB_REF sits at offset 288 in a
! 296-byte element.  Element addressing goes through the gfortran
! descriptor span (correct), but field offsets come from sizeof(T): every
! field AFTER the ALLOCATABLE components is written to the wrong byte
! offset of the native record.  LOADC.f03 is the first converted unit to
! write EIG_PARAMS(I)%STATSUB_REF — and the SOL 105 result changed.

      MODULE GAP_DT_LAYOUT_MOD

      IMPLICIT NONE

      SAVE

      INTEGER, PARAMETER      :: JCARD_LEN = 16

      TYPE EIG_TYPE
         CHARACTER(LEN=JCARD_LEN) :: METHOD           = ' '
         CHARACTER(LEN=JCARD_LEN) :: NORM             = 'MASS'
         CHARACTER(LEN=JCARD_LEN) :: LAP_MAT_TYPE     = 'DPB'
         CHARACTER(1)             :: VECS             = 'Y'
         INTEGER                  :: SID              = 0
         INTEGER                  :: N1               = 0
         INTEGER                  :: N2               = 0
         INTEGER                  :: COMP             = 0
         INTEGER                  :: GRID             = 0
         INTEGER                  :: LANCZOS_NEV_DELT = 2
         INTEGER                  :: MODE             = 2
         INTEGER                  :: MSGLVL           = 0
         INTEGER                  :: NCVFACL          = 3
         REAL(8)                  :: CRIT             = 0.0D0
         REAL(8)                  :: FRQ1             = 0.0D0
         REAL(8)                  :: FRQ2             = 0.0D0
         REAL(8)                  :: SIGMA            = -1.0D0
         INTEGER                  :: NUM_EIGENS       = 0
         INTEGER                  :: NVEC             = 0
         INTEGER                  :: NUM_FAIL_CRIT    = 0
         INTEGER                  :: MIJ_ROW          = 0
         INTEGER                  :: MIJ_COL          = 0
         REAL(8)                  :: MAXMIJ           = 0.0D0
         REAL(8),    ALLOCATABLE  :: EIGEN_VAL(:)
         INTEGER,    ALLOCATABLE  :: MODE_NUM(:)
         REAL(8),    ALLOCATABLE  :: GEN_MASS(:)
         REAL(8),    ALLOCATABLE  :: EIGEN_VEC(:,:)
         INTEGER                  :: STATSUB_REF      = 0
      END TYPE EIG_TYPE

      TYPE(EIG_TYPE), ALLOCATABLE :: EIG_PARAMS(:)

      END MODULE GAP_DT_LAYOUT_MOD
