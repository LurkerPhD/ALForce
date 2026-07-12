C gap_wh_facsf_call/main.f
C Source: benchmarks/NASTRAN-95/source/mis/ffread.f (line 406)
C Calls FACSF (a subroutine ENTRY) as a function:
C   I = FACSF(UNIVC)
C deepf2c generates dummy.h with void facsf_(void*), but main.cpp
C assigns the result, causing "void value not ignored" build error.
      PROGRAM GAP_WH_FACSF_CALL
      INTEGER ARG, RESULT
      ARG = 41
      RESULT = FACSF(ARG)
      PRINT *, 'PASS'
      END
