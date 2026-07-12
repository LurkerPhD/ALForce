C gap_wh_facsf_call/dummy.f
C Source: benchmarks/NASTRAN-95/source/mds/dummy.f
C Subroutine ENTRY FACSF(I) with 1 param.
C Called as function from main.f: RESULT = FACSF(ARG)
      SUBROUTINE DUMMY
      INTEGER N(1)
      CHARACTER*8 NAME
      ENTRY FACSF(I)
      I = I + 1
      RETURN
      END
