C gap_facsf_char_array_arg/main.f
C Source: benchmarks/NASTRAN-95/source/mis/ffread.f (I = FACSF(UNIVC))
C Calls FACSF (subroutine ENTRY with INTEGER dummy) passing a CHARACTER
C array actual.  alforce previously inflated facsf_'s signature to
C (void*, void*) because the CHARACTER array actual gained a hidden
C length slot (max_call_arg_counts), breaking the C++ build against the
C single-argument call site (the 17:33 NASTRAN regression).
      PROGRAM GAP_FACSF_CHAR_ARRAY
      CHARACTER*8 USE(2)
      INTEGER RESULT
      DATA USE / 'ARG1    ', 'ARG2    ' /
      RESULT = FACSF(USE)
      PRINT *, 'PASS'
      END
