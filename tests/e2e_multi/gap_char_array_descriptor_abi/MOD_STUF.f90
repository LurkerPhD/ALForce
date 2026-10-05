! gap_char_array_descriptor_abi — module side of the repro
! Source: benchmarks/MYSTRAN/Source/Modules/MODEL_STUF.f03 (ETYPE/EOFF/ESORT1/ESORT2/EPNT)
!
! MODEL_STUF.f03 declares ETYPE as CHARACTER(8*BYTE), ALLOCATABLE :: ETYPE(:) and
! EOFF as CHARACTER(1*BYTE), ALLOCATABLE :: EOFF(:) — cross-file module ALLOCATABLE
! CHARACTER arrays.  alforce converts this file to C++ so the module variables
! enter global_symbols as descriptor-backed fortran_array<fstring<N>,1> symbols
! (the generated MOD_STUF.h declares them extern), exactly like MODEL_STUF.h does
! for ELESORT.cpp in the MYSTRAN pipeline run.
      MODULE GAP_CHAR_ARR_MOD
      IMPLICIT NONE
      INTEGER, PARAMETER :: LONG = 4
      INTEGER(LONG), ALLOCATABLE :: ESORT1(:)
      INTEGER(LONG), ALLOCATABLE :: ESORT2(:)
      INTEGER(LONG), ALLOCATABLE :: EPNT(:)
      CHARACTER(8), ALLOCATABLE  :: ETYPE(:)
      CHARACTER(1), ALLOCATABLE  :: EOFF(:)
      END MODULE GAP_CHAR_ARR_MOD
