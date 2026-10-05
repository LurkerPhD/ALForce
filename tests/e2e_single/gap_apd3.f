C gap_apd3.f — source: benchmarks/NASTRAN-95/source/mis/apd3.f
C NEEDS_FNO_AUTOMATIC
C production cycle: baseline (apd3)  fail: BUILD_FAIL
C Fortran:   pass (compiles and runs)
C alforce:   FAIL — EQUIVALENCE group of 4 LOGICAL vars into IHEAD(3..6):
C            generated C++ declares only crank1; crank2/cntrl1/cntrl2 missing
      SUBROUTINE GAPAPD3
      LOGICAL         CNTRL1,CNTRL2,CRANK1,CRANK2
      DIMENSION       IHEAD(10)
      EQUIVALENCE     (CRANK1,IHEAD(3)),(CRANK2,IHEAD(4)),
     1                (CNTRL1,IHEAD(5)),(CNTRL2,IHEAD(6))
      CRANK1 = .FALSE.
      CRANK2 = .FALSE.
      CNTRL1 = .TRUE.
      CNTRL2 = .TRUE.
      IF (.NOT.CRANK1 .AND. CRANK2 .AND. CNTRL1 .AND. CNTRL2)
     1    PRINT *, 'OK'
      END
      program main
        call gapapd3
        print *, 'GAPAPD3 done'
      end
