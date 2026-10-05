! gap_common_var_pollutes_module_array — a COMMON-block variable named ME,
! typed INTEGER, declared in a BLOCK DATA unit.  It shares the name with the
! module variable ME declared as REAL(DOUBLE), ALLOCATABLE :: ME(:,:) in
! gap_pollute_mod.  Both land in alforce's cross-unit global symbol table;
! the COMMON member's INTEGER type pollutes the module variable, so the module
! array is lowered as a bare INTEGER scalar.
!
! Source: benchmarks/MYSTRAN/Source/Modules/BANDIT/BANDIT_BLOCK_DATA.f90
!   COMMON /ELEM/ NTYPE, VYPE(160), TYPE(160), WYPE(160), ME(160), NELEM(160), MDIM
!   INTEGER NTYPE, ME, NELEM, MDIM
! vs. benchmarks/MYSTRAN/Source/Modules/MODEL_STUF.f03
!   REAL(DOUBLE), ALLOCATABLE :: ME(:,:)
BLOCK DATA GAP_POLLUTE_BD
  COMMON /ELEM/ NTYPE, VYPE(160), TYPE(160), WYPE(160), ME(160), NELEM(160), MDIM
  INTEGER VYPE, TYPE, WYPE
  INTEGER NTYPE, ME, NELEM, MDIM
  DATA MDIM/160/
END BLOCK DATA GAP_POLLUTE_BD
