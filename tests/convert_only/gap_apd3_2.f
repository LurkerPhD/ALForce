C CONVERT_ONLY
C NEEDS_FNO_AUTOMATIC
C CHECK: HAS f2c_logical& crank2
C CHECK: HAS f2c_logical& cntrl1
C CHECK: HAS f2c_logical& cntrl2
C
C gap_apd3_2 — EQUIVALENCE reference aliases dropped under --fno-automatic
C Source: benchmarks/NASTRAN-95/source/mis/apd3.f
C Prod cycle: baseline (apd3)  Failure: BUILD_FAIL
C   apd3.cpp:214/221/222: error: 'crank2'/'cntrl1'/'cntrl2' was not declared
C
C Root cause: lower_to_cppir.py hoists EQUIVALENCE-group primaries to file
C scope when any group member is SAVE'd (-fno-automatic marks every local
C SAVE).  CRANK2/CNTRL1/CNTRL2 are the primaries of groups (CRANK2,IHEAD(4)),
C (CNTRL1,IHEAD(5)), (CNTRL2,IHEAD(6)) whose storage lives in group 1's
C CRANK1 — emit_equiv_aliases declares them as 'f2c_logical&' reference
C aliases, and the hoist code DISCARDS every CppReferenceType declaration.
C The CHECK asserts the reference aliases are emitted (not dropped).
      SUBROUTINE GAPAPD3
      LOGICAL         CNTRL1,CNTRL2,CRANK1,CRANK2
      DIMENSION       IHEAD(10)
      EQUIVALENCE     (CRANK1,IHEAD(3)),(CRANK2,IHEAD(4)),
     1                (CNTRL1,IHEAD(5)),(CNTRL2,IHEAD(6))
      CRANK1 = .FALSE.
      CRANK2 = .FALSE.
      CNTRL1 = .TRUE.
      CNTRL2 = .TRUE.
      END
