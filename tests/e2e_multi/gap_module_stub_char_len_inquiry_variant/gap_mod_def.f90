      MODULE GAP_MOD

! Variant of gap_mod_def.f90: in addition to the LEN() inquiry length
! (CHARACTER(LEN(TSET_CHR_LEN))) it declares TITL with a plain
! USE-imported INTEGER named constant length (CHARACTER(len=NCHARS)).
! The module stub serializer must emit both correctly:
!   CHARACTER(len=LEN(TSET_CHR_LEN)), ALLOCATABLE :: TSET(:,:)
!   CHARACTER(len=NCHARS),            ALLOCATABLE :: TITL(:)
! Wrapping NCHARS in LEN() (a proxy "fix" that ignores the
! `length_inquiry` flag) makes gfortran reject the stub.

      USE GAP_LEN_PARAM, ONLY : TSET_CHR_LEN, NCHARS
      IMPLICIT NONE
      CHARACTER(LEN(TSET_CHR_LEN)), ALLOCATABLE :: TSET(:,:)
      CHARACTER(len=NCHARS), ALLOCATABLE :: TITL(:)

      END MODULE GAP_MOD
