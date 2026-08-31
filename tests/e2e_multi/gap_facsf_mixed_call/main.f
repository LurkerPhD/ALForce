C gap_facsf_mixed_call/main.f
C Sources: benchmarks/NASTRAN-95/source/mds/ff.f (CHARACTER array USE),
C          benchmarks/NASTRAN-95/source/mis/ffread.f (INTEGER array UNIVC)
C Calls FACSF (a subroutine ENTRY with an INTEGER dummy) with BOTH a
C CHARACTER array actual and an INTEGER array actual.  The CHARACTER
C array call carries a hidden length slot, which pads facsf_'s
C definition signature to (void*, f2c_len); the INTEGER array call
C emits a single data-pointer argument, which then does not match the
C padded declaration (NASTRAN ffread.cpp "too few arguments" build
C break).  The hidden length slot's default must live in the .h
C declaration so the shorter call site still compiles.
      PROGRAM GAP_FACSF_MIXED
      CHARACTER*8 USE(2)
      INTEGER RESULT
      DATA USE / 'ARG1    ', 'ARG2    ' /
      RESULT = FACSF(USE)
      CALL INTCALL
      PRINT *, 'PASS'
      END
      SUBROUTINE INTCALL
      INTEGER UNIVC(11)
      INTEGER I
      I = FACSF(UNIVC)
      END
