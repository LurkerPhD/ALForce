C gap_unit5_cpp_stdin — Fortran main opens unit 5, C++ subroutine reads it
C
C Source of gap: NASTRAN-95 mixed build (baseline.log DIFF D01-00-0A).
C   Main program nastran.f90 does OPEN(UNIT=5,FILE='<input>.inp') via the
C   gfortran runtime, then C++-converted subroutines (semint→nascar→xread→
C   ffread) execute READ(5,...).  alforce's UnitManager::init_defaults()
C   hard-codes unit 5 to stdin (unit_manager.h: units_[5] = UnitInfo{stdin,...})
C   with no _sync_fortran_stdin() equivalent to _sync_fortran_stdout().
C   So the C++ READ(5) hits stdin — subprocess DEVNULL in tests/benchmark —
C   which is EOF → "USER FATAL MESSAGE 74, EOF ENCOUNTERED ON UNIT 5".
C
C This minimal case reproduces the exact mixed structure: Fortran main
C (not converted) opens unit 5 on a real file; the converted subroutine
C (readcard.f → readcard.cpp) reads unit 5.  Fortran build reads the file
C correctly; C++ build reads stdin (EOF) and prints garbage/empty.
C
C Prod cycle: baseline (all-stem mixed build)   FAIL: DIFF (FATAL 74)
C Fortran:  PASS (reads cards.txt via unit 5)
C alforce:  FAIL (C++ READ(5) reads stdin → EOF → wrong output / crash)
      PROGRAM GAPU5
      CHARACTER*8 CARD
      OPEN(UNIT=5, FILE='data/gap_unit5_cpp_stdin/cards.txt',
     &     STATUS='OLD')
      CALL READCARD(CARD)
      PRINT *, 'CARD1=[', CARD, ']'
      CALL READCARD(CARD)
      PRINT *, 'CARD2=[', CARD, ']'
      CLOSE(5)
      IF (CARD .EQ. 'CARD2BBB') THEN
        PRINT *, 'PASS: unit5 input read correctly'
      ELSE
        PRINT *, 'FAIL: unit5 input wrong'
      END IF
      END
