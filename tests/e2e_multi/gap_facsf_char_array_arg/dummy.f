C gap_facsf_char_array_arg/dummy.f
C Source: benchmarks/NASTRAN-95/source/mds/dummy.f (ENTRY FACSF)
C ENTRY FACSF(I) has an INTEGER dummy, but the call site passes a
C CHARACTER array actual (NASTRAN mis/ffread.f I = FACSF(UNIVC)).
C The INTEGER dummy must NOT gain a hidden CHARACTER length slot.
      SUBROUTINE DUMMY
      CHARACTER*8 NAME
      ENTRY FACSF(I)
      I = I + 1
      RETURN
      END
