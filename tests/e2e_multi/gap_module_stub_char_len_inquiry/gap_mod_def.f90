      MODULE GAP_MOD

! Module analogous to MYSTRAN Modules/DOF_TABLES.f90: an allocatable
! CHARACTER array whose length is a LEN() inquiry on a CHARACTER entity
! imported from another module:
!
!   USE SCONTR, ONLY: TSET_CHR_LEN
!   CHARACTER(LEN(TSET_CHR_LEN)), ALLOCATABLE :: TSET(:,:)
!
! When this module is converted to C++, step6_transpile.py generates a
! module stub for the still-Fortran consumers.  _module_decl_to_fortran
! ignores the `length_inquiry` flag (AST: length_inquiry=true,
! length_name=TSET_CHR_LEN) and emits `CHARACTER(len=TSET_CHR_LEN)` —
! dropping the LEN() wrapper.  Since TSET_CHR_LEN is CHARACTER, gfortran
! rejects the stub:
!
!   Error: Expression at (1) must be of INTEGER type, found CHARACTER
!
! so gap_mod.mod is never produced, and the Fortran consumer main.f90 fails
! with:
!
!   Fatal Error: Cannot open module file 'gap_mod.mod'
!
! Mirrors the MYSTRAN mixed-build break in bisect log 041.log: every
! Interfaces files USEing DOF_TABLES fails with `Cannot open module file
! 'dof_tables.mod'` because dof_tables_stub.f90 (CHARACTER(len=TSET_CHR_LEN))
! fails to compile.

      USE GAP_LEN_PARAM, ONLY : TSET_CHR_LEN
      IMPLICIT NONE
      CHARACTER(LEN(TSET_CHR_LEN)), ALLOCATABLE :: TSET(:,:)

      END MODULE GAP_MOD
